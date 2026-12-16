"""Response-lag estimation with four independent methods and a consensus rule.

Question answered: "how long after rain / a water-level change / a temperature change / an
excavation advance / a traffic change does this instrument respond?"

Pipeline
    1. prepare    resample, difference, remove rain effects (for reservoir/temperature),
                  AR-prewhiten smooth drivers; all four methods then see the same input
    2. estimate   four methods, each returning a lag in steps:
                    CCF       peak of the cross-correlation function
                    DTW       median offset of a one-sided constrained warping path
                    Granger   lag whose single driver term most improves an AR model of y
                    LightGBM  most important lagged-driver feature in a gradient-boosted model
    3. consensus  the lag is accepted only if at least 3 methods agree within tolerance;
                  otherwise it is reported as inconclusive rather than guessed.
    4. uncertainty moving-block bootstrap of the aligned pairs (block = max(2x the driver
                  decorrelation time, 2x max lag + 1); a fixed number of resamples per method
                  (100 for CCF / Granger, 30 for DTW / LightGBM, whose resamples use the last
                  1200 pairs / 40 trees; ``BOOT_N``), no time budget, seeded) gives a 90 %
                  interval per method; the consensus interval is the union of the agreeing
                  methods' intervals clipped to the consensus lag +- tolerance; confidence
                  high / medium / low / none
                  (``grade``); the CCF correlogram is returned for plotting.

Model store (kind ``lag``, subject ``"SENSOR|driver"``): ``fit_state`` keeps the per-method
estimates, the bootstrap resamples, the correlogram and the point-estimate LightGBM booster
(``model_to_string`` text, never pickle); ``result_from_state`` turns a state into the result
(consensus, intervals, grade), so a stored state gives exactly the result of its fit.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

import numpy as np
import pandas as pd
from scipy import stats

from . import store as ms
from .accessor import AssetData


@dataclass(frozen=True)
class LagSettings:
    freq: str                # analysis resolution
    step_hours: float        # hours per step at that resolution
    max_lag: int             # largest lag searched, in steps
    window_days: int         # most recent data used
    difference_driver: bool  # slow drivers are differenced; rainfall is already impulsive
    prewhiten: bool          # AR prewhitening suits smooth drivers, not intermittent rain
    control_rainfall: bool   # remove rain effects first (rain also drives the reservoir)


# Chosen by validating against the synthetic ground truth (see sensorsense.validation):
#   rainfall     hourly; raw CCF (prewhitening an intermittent input distorts it)
#   water_level  daily (the water balance is daily); rain effects removed first; no
#                prewhitening, since daily level changes are already close to white after that
#   temperature  daily, prewhitened to remove weather persistence; rain effects removed
#   excavation   daily advance (differenced progress); excavation works in shifts and days, so
#                hourly detail is noise; prewhitened against the weekly work pattern
#   traffic      hourly, prewhitened: traffic has a strong daily cycle that would otherwise put
#                CCF peaks at every multiple of 24 h
SETTINGS: dict[str, LagSettings] = {
    "rainfall": LagSettings("h", 1.0, 72, 365, difference_driver=False, prewhiten=False,
                            control_rainfall=False),
    "water_level": LagSettings("D", 24.0, 25, 730, difference_driver=True, prewhiten=False,
                               control_rainfall=True),
    "temperature": LagSettings("D", 24.0, 10, 730, difference_driver=True, prewhiten=True,
                               control_rainfall=True),
    "excavation": LagSettings("D", 24.0, 20, 730, difference_driver=True, prewhiten=True,
                              control_rainfall=False),
    "traffic": LagSettings("h", 1.0, 48, 180, difference_driver=False, prewhiten=True,
                           control_rainfall=False),
}
RAIN_CONTROL_HOURS = 96   # rain effects removed over this many hours of distributed lags
PREWHITEN_HOURS = 72      # AR model memory used for prewhitening
MIN_AGREEING_METHODS = 3


# --------------------------------------------------------------------------- preparation
def _residualize(target: np.ndarray, controls: np.ndarray) -> np.ndarray:
    design = np.column_stack([np.ones(len(target)), controls])
    coef, *_ = np.linalg.lstsq(design, target, rcond=None)
    return target - design @ coef


def prepare(driver: pd.Series, response: pd.Series, settings: LagSettings,
            rainfall: pd.Series | None = None) -> tuple[np.ndarray, np.ndarray]:
    """Return aligned (x, y): driver input and differenced response, without NaNs.

    Differencing the response removes seasonal levels and slow drift, so the methods see how
    each *change* in the response follows the driver. When ``rainfall`` is given, its
    distributed-lag effect is regressed out of both series first (Frisch-Waugh), because rain
    raises the reservoir and the instrument at the same time and would otherwise pull every
    reservoir lag toward zero.
    """
    end = response.index.max()
    start = end - pd.Timedelta(days=settings.window_days)
    frame = pd.concat({"x": driver, "y": response}, axis=1)
    if settings.difference_driver:
        frame["x"] = frame["x"].diff()
    frame["y"] = frame["y"].diff()

    n_rain_lags = int(RAIN_CONTROL_HOURS / settings.step_hours) + 1
    if rainfall is not None:
        for k in range(n_rain_lags):
            frame[f"rain_{k}"] = rainfall.shift(k)
    frame = frame.loc[start:end].dropna()
    x, y = frame["x"].to_numpy(), frame["y"].to_numpy()
    if rainfall is not None:
        controls = frame[[f"rain_{k}" for k in range(n_rain_lags)]].to_numpy()
        x, y = _residualize(x, controls), _residualize(y, controls)
    if settings.prewhiten:
        x, y = prewhiten(x, y, order=max(2, int(PREWHITEN_HOURS / settings.step_hours)))
    return x, y


def _ar_coefficients(x: np.ndarray, order: int) -> np.ndarray:
    """Least-squares AR(order) fit of x (no intercept; x is roughly zero-mean)."""
    rows = np.column_stack([x[order - k - 1 : len(x) - k - 1] for k in range(order)])
    coef, *_ = np.linalg.lstsq(rows, x[order:], rcond=None)
    return coef


def prewhiten(x: np.ndarray, y: np.ndarray, order: int) -> tuple[np.ndarray, np.ndarray]:
    """Box-Jenkins prewhitening: filter both series with the driver's AR model.

    Without this the driver's own autocorrelation smears the CCF peak over many lags.
    """
    x = x - x.mean()
    y = y - y.mean()
    coef = _ar_coefficients(x, order)

    def whiten(s: np.ndarray) -> np.ndarray:
        out = s[order:].copy()
        for k in range(order):
            out -= coef[k] * s[order - k - 1 : len(s) - k - 1]
        return out

    return whiten(x), whiten(y)


def _lagged_pairs(x: np.ndarray, y: np.ndarray, lag: int) -> tuple[np.ndarray, np.ndarray]:
    """Pairs (x[t - lag], y[t])."""
    return (x[: len(x) - lag], y[lag:]) if lag else (x, y)


# --------------------------------------------------------------------------- methods
def ccf_lag(x: np.ndarray, y: np.ndarray, max_lag: int) -> dict:
    xw, yw = x - x.mean(), y - y.mean()
    corr = np.array([np.corrcoef(*_lagged_pairs(xw, yw, k))[0, 1] for k in range(max_lag + 1)])
    best = int(np.nanargmax(np.abs(corr)))
    return {"lag": best, "peak_corr": round(float(corr[best]), 3),
            "significance_threshold": round(2 / np.sqrt(len(xw)), 3),
            "significant": bool(abs(corr[best]) > 2 / np.sqrt(len(xw)))}


def _zscore(s: np.ndarray) -> np.ndarray:
    return (s - s.mean()) / (s.std() or 1.0)


def dtw_path(x: np.ndarray, y: np.ndarray, max_lag: int) -> np.ndarray:
    """Constrained DTW where y may only lag x by 0..max_lag steps.

    Cell (i, k) aligns y[i] with x[i - k]. Returns the optimal path as rows of (i, j).
    """
    n = len(y)
    width = max_lag + 1
    cost = np.full((n, width), np.inf)
    move = np.zeros((n, width), dtype=np.int8)  # 0 diagonal, 1 from (i-1, j), 2 from (i, j-1)
    dist = np.full((n, width), np.inf)
    for k in range(width):
        dist[k:, k] = (y[k:] - x[: n - k]) ** 2

    cost[0, 0] = dist[0, 0]
    inf = float("inf")
    for i in range(1, n):
        prev = cost[i - 1]
        diagonal = prev                                       # (i-1, j-1): same k
        vertical = np.concatenate([[np.inf], prev[:-1]])     # (i-1, j):   k-1
        best_prev = np.minimum(diagonal, vertical).tolist()
        choice = np.where(vertical < diagonal, 1, 0).tolist()
        # the same-row recursion is sequential: run it on Python floats (identical IEEE
        # arithmetic, ~5x faster than indexing numpy scalars)
        drow = dist[i].tolist()
        row = cost[i].tolist()
        mrow = move[i].tolist()
        for k in range(min(i, max_lag), -1, -1):              # (i, j-1): k+1, same row
            left = row[k + 1] if k + 1 < width else inf
            if left < best_prev[k]:
                row[k], mrow[k] = drow[k] + left, 2
            else:
                row[k], mrow[k] = drow[k] + best_prev[k], choice[k]
        cost[i] = row
        move[i] = mrow

    i, k = n - 1, int(np.argmin(cost[n - 1]))
    path = [(i, i - k)]
    while i > 0 or k > 0:
        step = move[i, k]
        if step == 0:
            i -= 1
        elif step == 1:
            i, k = i - 1, k - 1
        else:
            k += 1
        if i < 0 or k < 0 or k >= width:
            break
        path.append((i, i - k))
    return np.array(path[::-1])


def dtw_lag(x: np.ndarray, y: np.ndarray, max_lag: int, max_points: int = 2500) -> dict:
    """Median warping offset, measured where the driver is actively changing."""
    x, y = x[-max_points:], y[-max_points:]
    xs = pd.Series(x).rolling(3, center=True, min_periods=1).mean().to_numpy()
    ys = pd.Series(y).rolling(3, center=True, min_periods=1).mean().to_numpy()
    path = dtw_path(_zscore(xs), _zscore(ys), max_lag)
    offsets = path[:, 0] - path[:, 1]
    activity = np.abs(_zscore(xs))[path[:, 1]]
    informative = activity >= np.quantile(activity, 0.9)
    lag = int(np.median(offsets[informative]))
    return {"lag": lag, "path_length": int(len(path))}


def granger_lag(x: np.ndarray, y: np.ndarray, max_lag: int, ar_order: int = 3) -> dict:
    """For each lag L, F-test whether adding x[t-L] to an AR(ar_order) model of y helps.

    All lags at once via Frisch-Waugh-Lovell: with r_y, r_x the residuals of the target and
    of x[t-L] on the AR design, RSS_full = RSS_restricted - (r_x . r_y)^2 / (r_x . r_x)."""
    start = max(max_lag, ar_order)
    target = y[start:]
    own = np.column_stack([np.ones(len(target))]
                          + [y[start - k : len(y) - k] for k in range(1, ar_order + 1)])
    q, _ = np.linalg.qr(own)
    r_y = target - q @ (q.T @ target)
    rss_restricted = float(r_y @ r_y)
    dof = len(target) - own.shape[1] - 1

    lagged = np.column_stack([x[start - lag : len(x) - lag] for lag in range(max_lag + 1)])
    r_x = lagged - q @ (q.T @ lagged)
    sxx = np.sum(r_x ** 2, axis=0)
    gain = np.where(sxx > 1e-12 * max(float(sxx.max()), 1e-300), (r_x.T @ r_y) ** 2
                    / np.where(sxx > 0, sxx, 1.0), 0.0)
    rss_full = np.maximum(rss_restricted - gain, 1e-300)
    f_stats = (rss_restricted - rss_full) / (rss_full / dof)
    best = int(np.argmax(f_stats))
    p_value = float(stats.f.sf(f_stats[best], 1, dof)) * (max_lag + 1)  # Bonferroni
    return {"lag": best, "f_stat": round(float(f_stats[best]), 2),
            "p_value": min(1.0, p_value), "significant": p_value < 0.01}


def ml_lag(x: np.ndarray, y: np.ndarray, max_lag: int, seed: int = 0,
           n_estimators: int = 200, keep_model: bool = False) -> dict:
    """Gradient-boosted model of y from lagged x; the most important lag wins."""
    start = max_lag
    features = np.column_stack([x[start - k : len(x) - k] for k in range(max_lag + 1)]
                               + [y[start - 1 : len(y) - 1]])
    target = y[start:]
    import lightgbm as lgb  # imported lazily: it is the slowest import in the package

    model = lgb.LGBMRegressor(n_estimators=n_estimators, learning_rate=10.0 / n_estimators,
                              num_leaves=15, n_jobs=1,
                              importance_type="gain", random_state=seed, verbose=-1)
    model.fit(features, target)
    importance = np.asarray(model.feature_importances_, dtype=float)[: max_lag + 1]
    share = importance / (importance.sum() or 1.0)
    best = int(np.argmax(importance))
    out = {"lag": best, "importance_share": round(float(share[best]), 3)}
    if keep_model:
        out["_booster"] = model.booster_.model_to_string()
    return out


def booster_lag(booster, max_lag: int) -> int:
    """Lag of a fitted (e.g. stored) LightGBM booster: largest gain among the lag features."""
    gain = np.asarray(booster.feature_importance(importance_type="gain"), dtype=float)
    return int(np.argmax(gain[: max_lag + 1]))


# --------------------------------------------------------------------------- uncertainty
# Fixed, load-independent resample counts (results depend only on the data and the seed).
BOOT_N = {"ccf": 100, "granger": 100,   # cheap estimators: the skill's >= 100
          "dtw": 30, "lightgbm": 30}    # ~0.1-1.5 s per fit: fixed smaller count
# DTW / LightGBM resamples use the same estimator as the point estimate except: DTW on the
# most recent BOOT_DTW_POINTS pairs of each resample (the point estimate uses 2500) and
# LightGBM with BOOT_LGB_TREES trees (learning rate 10 / trees, so the same total shrinkage).
BOOT_DTW_POINTS = 1200
BOOT_LGB_TREES = 40
BOOT_TARGET = 100                        # default for ``block_bootstrap``
CI_LEVEL = 0.90


def decorrelation_steps(x: np.ndarray, max_steps: int = 500) -> int:
    """First lag where the driver autocorrelation drops below 1/e."""
    xc = x - x.mean()
    var = float(xc @ xc) or 1.0
    for k in range(1, min(max_steps, len(x) // 4)):
        if float(xc[:-k] @ xc[k:]) / var < np.exp(-1):
            return k
    return min(max_steps, len(x) // 4)


def block_bootstrap(x: np.ndarray, y: np.ndarray, estimator, block: int, rng,
                    n_target: int = BOOT_TARGET) -> np.ndarray:
    """Lags re-estimated on ``n_target`` moving-block resamples of the aligned (x, y) pairs.

    Blocks of consecutive pairs keep the lag structure inside each block (block >= 2x the
    decorrelation time of the driver and > max lag); blocks are concatenated in random order.
    The count is fixed (no time budget), so a seeded ``rng`` gives reproducible results; a
    resample whose estimator fails is dropped (the returned length says how many succeeded)."""
    n = len(x)
    block = int(min(max(block, 2), n // 2))
    n_blocks = int(np.ceil(n / block))
    out = []
    for _ in range(n_target):
        starts = rng.integers(0, n - block + 1, n_blocks)
        idx = (starts[:, None] + np.arange(block)[None, :]).ravel()[:n]
        try:
            out.append(float(estimator(x[idx], y[idx])))
        except (ValueError, np.linalg.LinAlgError):
            pass
    return np.asarray(out)


def correlogram(x: np.ndarray, y: np.ndarray, max_lag: int, step_hours: float) -> dict:
    xw, yw = x - x.mean(), y - y.mean()
    vals = [float(np.corrcoef(*_lagged_pairs(xw, yw, k))[0, 1]) for k in range(max_lag + 1)]
    return {"lags_hours": [k * step_hours for k in range(max_lag + 1)],
            "values": [round(v, 4) if np.isfinite(v) else 0.0 for v in vals],
            "significance": round(2 / np.sqrt(len(xw)), 4)}


def grade(verdict: dict, ci: tuple[float, float] | None, n_methods: int) -> str:
    """high = all methods agree and CI <= 2 steps; medium = >= 3 agree and CI <= 4 steps;
    low = accepted but wide CI; none = not accepted."""
    if not verdict["accepted"]:
        return "none"
    width = (ci[1] - ci[0]) if ci else np.inf
    n_agree = len(verdict["agreeing_methods"])
    if n_agree == n_methods and width <= 2:
        return "high"
    if width <= 4:
        return "medium"
    return "low"


# --------------------------------------------------------------------------- consensus
def consensus(estimates: dict[str, int], tolerance_steps: int = 1,
              relative_tolerance: float = 0.25) -> dict:
    """Accept a lag only if enough methods agree around their median."""
    values = np.array(list(estimates.values()), dtype=float)
    median = float(np.median(values))
    tol = max(tolerance_steps, relative_tolerance * median)
    agreeing = [m for m, v in estimates.items() if abs(v - median) <= tol]
    accepted = len(agreeing) >= MIN_AGREEING_METHODS
    lag = float(np.median([estimates[m] for m in agreeing])) if agreeing else median
    return {"lag_steps": lag if accepted else None, "agreeing_methods": agreeing,
            "agreement": f"{len(agreeing)}/{len(values)}", "accepted": accepted,
            "tolerance_steps": round(tol, 2)}


# --------------------------------------------------------------------------- state
SCHEMA_VERSION = 1


@dataclass
class LagState:
    """Fitted lag analysis of one (instrument, driver) pair (model store kind ``lag``)."""
    code: str
    driver: str
    methods: dict[str, dict]                  # point estimate per method (JSON-safe)
    boots: dict[str, np.ndarray]              # bootstrap lags per method (steps)
    correlogram: dict
    block: int
    n_samples: int
    booster: str = ""                         # point LightGBM model, model_to_string() text
    train_end: str | None = None              # last reading the fit read (iso)
    extra: dict = field(default_factory=dict)


def subject(code: str, driver: str) -> str:
    return f"{code}|{driver}"


def _controls_rain(ad: AssetData, driver: str) -> bool:
    return SETTINGS[driver].control_rainfall and "rainfall" in ad.driver_sensors \
        and driver != "rainfall"


def inputs_of(ad: AssetData, code: str, driver: str) -> list[str]:
    """Instruments the lag fit reads: the sensor, the driver instrument and the rain gauge
    when rain effects are removed first."""
    codes = {code, ad.driver_sensors[driver]}
    if _controls_rain(ad, driver):
        codes.add(ad.driver_sensors["rainfall"])
    return sorted(codes)


def fingerprint_inputs(ad: AssetData, code: str, driver: str) -> dict:
    hyper = {"settings": asdict(SETTINGS[driver]), "boot_n": dict(BOOT_N),
             "boot_dtw_points": BOOT_DTW_POINTS, "boot_lgb_trees": BOOT_LGB_TREES,
             "rain_control_hours": RAIN_CONTROL_HOURS, "prewhiten_hours": PREWHITEN_HOURS}
    return ms.fingerprint_inputs(ad, "lag", subject(code, driver), SCHEMA_VERSION, hyper,
                                 inputs=inputs_of(ad, code, driver))


def fit_state(ad: AssetData, code: str, driver: str) -> LagState:
    """Point estimates, bootstrap resamples and correlogram of ``code`` vs ``driver``."""
    settings = SETTINGS[driver]
    rain = ad.driver_series("rainfall", settings.freq).fillna(0.0) \
        if _controls_rain(ad, driver) else None
    x, y = prepare(ad.driver_series(driver, settings.freq), ad.as_series(code, settings.freq),
                   settings, rainfall=rain)
    if len(x) < 5 * settings.max_lag or np.std(x) == 0 or np.std(y) == 0:
        raise ValueError(f"not enough data for {code} vs {driver}")

    L = settings.max_lag
    methods = {"ccf": ccf_lag(x, y, L), "dtw": dtw_lag(x, y, L),
               "granger": granger_lag(x, y, L), "lightgbm": ml_lag(x, y, L, keep_model=True)}
    booster = methods["lightgbm"].pop("_booster")

    # moving-block bootstrap per method (seeded: results are reproducible)
    rng = np.random.default_rng(0)
    block = max(2 * decorrelation_steps(x), 2 * L + 1)
    estimators = {"ccf": lambda a, b: ccf_lag(a, b, L)["lag"],
                  "dtw": lambda a, b: dtw_lag(a, b, L, max_points=BOOT_DTW_POINTS)["lag"],
                  "granger": lambda a, b: granger_lag(a, b, L)["lag"],
                  "lightgbm": lambda a, b: ml_lag(a, b, L, n_estimators=BOOT_LGB_TREES)["lag"]}
    boots = {name: np.asarray(block_bootstrap(x, y, est, block, rng, n_target=BOOT_N[name]),
                              dtype=float)
             for name, est in estimators.items()}
    last = ms.last_reading(ad, inputs_of(ad, code, driver))
    return LagState(code=code, driver=driver, methods=methods, boots=boots,
                    correlogram=correlogram(x, y, L, settings.step_hours), block=int(block),
                    n_samples=int(len(x)), booster=booster,
                    train_end=None if last is None else pd.Timestamp(last).isoformat())


def result_from_state(state: LagState) -> dict:
    """schemas.LagResult from a fitted (or stored) state: consensus, intervals, grade."""
    settings = SETTINGS[state.driver]
    step = settings.step_hours
    methods = {name: dict(m) for name, m in state.methods.items()}
    verdict = consensus({name: m["lag"] for name, m in methods.items()})
    lo_q, hi_q = (1 - CI_LEVEL) / 2, 1 - (1 - CI_LEVEL) / 2
    for name in methods:
        boots = state.boots.get(name, np.zeros(0))
        if len(boots):
            lo, hi = np.quantile(boots, [lo_q, hi_q])
            # the point estimate is always inside its own interval
            lo, hi = min(lo, methods[name]["lag"]), max(hi, methods[name]["lag"])
            methods[name].update({"ci_low_hours": float(lo) * step,
                                  "ci_high_hours": float(hi) * step,
                                  "n_bootstrap": int(len(boots))})

    ci_steps = None
    if verdict["accepted"]:
        med = verdict["lag_steps"]
        tol = verdict["tolerance_steps"]
        agree = verdict["agreeing_methods"]
        lows = [methods[m].get("ci_low_hours", methods[m]["lag"] * step) / step for m in agree]
        highs = [methods[m].get("ci_high_hours", methods[m]["lag"] * step) / step for m in agree]
        ci_steps = (max(min(lows), med - tol), min(max(highs), med + tol))
    confidence = grade(verdict, ci_steps, len(methods))
    lag_h = None if verdict["lag_steps"] is None else verdict["lag_steps"] * step
    return {"code": state.code, "sensor_id": state.code, "driver": state.driver,
            "resolution": settings.freq,
            "lag_hours": lag_h, "accepted": verdict["accepted"],
            "agreement": verdict["agreement"], "agreeing_methods": verdict["agreeing_methods"],
            "methods": {name: {**m, "lag_hours": m["lag"] * step} for name, m in methods.items()},
            "consensus_ci_hours": None if ci_steps is None
            else (ci_steps[0] * step, ci_steps[1] * step),
            "confidence": confidence,
            "correlogram": {k: list(v) if isinstance(v, list) else v
                            for k, v in state.correlogram.items()},
            "ci_level": CI_LEVEL, "bootstrap_block_steps": int(state.block),
            "bootstrap_note": f"moving-block bootstrap, fixed counts {BOOT_N}; DTW resamples "
                              f"on the last {BOOT_DTW_POINTS} pairs, LightGBM resamples with "
                              f"{BOOT_LGB_TREES} trees",
            "n_samples": int(state.n_samples)}


def state_to_payload(state: LagState) -> tuple[dict, dict[str, np.ndarray]]:
    """(meta, arrays): estimates / correlogram in meta, bootstrap lags as float64 arrays, the
    LightGBM booster as its ``model_to_string`` text (uint8)."""
    meta = {"code": state.code, "driver": state.driver, "methods": state.methods,
            "correlogram": state.correlogram, "block": int(state.block),
            "n_samples": int(state.n_samples), "train_end": state.train_end,
            "boot_methods": sorted(state.boots), "extra": state.extra}
    arrays = {f"boots_{k}": np.asarray(v, dtype=np.float64) for k, v in state.boots.items()}
    arrays["booster_lightgbm"] = ms.text_to_array(state.booster)
    return ms.json_safe(meta), arrays


def state_from_payload(meta: dict, arrays: dict[str, np.ndarray]) -> LagState:
    return LagState(code=meta["code"], driver=meta["driver"],
                    methods={k: dict(v) for k, v in meta["methods"].items()},
                    boots={k: np.asarray(arrays[f"boots_{k}"], dtype=float)
                           for k in meta["boot_methods"]},
                    correlogram=dict(meta["correlogram"]), block=int(meta["block"]),
                    n_samples=int(meta["n_samples"]),
                    booster=ms.array_to_text(arrays["booster_lightgbm"]),
                    train_end=meta.get("train_end"), extra=dict(meta.get("extra") or {}))


def validate_state(state: LagState) -> None:
    """Raise ``store.InvalidState`` unless ``state`` is complete: all four methods with an
    integer lag in [0, max_lag], finite bootstrap lags, a correlogram of max_lag + 1 values, a
    LightGBM model text; and it must turn into a result."""
    ms.need(isinstance(state, LagState) and state.driver in SETTINGS, "not a LagState")
    L = SETTINGS[state.driver].max_lag
    ms.need(isinstance(state.methods, dict) and set(state.methods) == set(BOOT_N), "methods")
    for name, m in state.methods.items():
        lag_ = m.get("lag") if isinstance(m, dict) else None
        ms.need(isinstance(lag_, int) and not isinstance(lag_, bool) and 0 <= lag_ <= L,
                f"{name}: lag")
    ms.need(isinstance(state.boots, dict) and set(state.boots) == set(BOOT_N), "boots")
    for name, b in state.boots.items():
        ms.need_array(b, f"boots_{name}", 1, "f", finite=True)
        # a fixed number of resamples per method; only the odd failed resample is dropped
        ms.need(BOOT_N[name] // 2 <= len(b) <= BOOT_N[name], f"boots_{name}: count")
    cg = state.correlogram
    ms.need(isinstance(cg, dict) and isinstance(cg.get("values"), list)
            and isinstance(cg.get("lags_hours"), list)
            and len(cg["values"]) == len(cg["lags_hours"]) == L + 1, "correlogram")
    ms.need(isinstance(state.block, int) and state.block >= 2, "block")
    ms.need(isinstance(state.n_samples, int) and state.n_samples > 0, "n_samples")
    ms.need(isinstance(state.booster, str) and state.booster.startswith("tree"), "booster")
    result_from_state(state)


def train_window(ad: AssetData, state: LagState) -> dict:
    """Training window: every reading of the inputs up to the day of the last one read."""
    end = state.train_end or ad.data_range()[1]
    return ms.make_train_window(ad, inputs_of(ad, state.code, state.driver), None, end,
                                state.n_samples)


def _metrics(state: LagState) -> dict:
    return {"n_samples": float(state.n_samples)} | {
        f"lag_steps_{k}": float(m["lag"]) for k, m in state.methods.items()}


def lag_state(ad: AssetData, code: str, driver: str, store=None) -> LagState:
    """Fitted state of (code, driver): loaded from ``store`` (default ``ad.model_store``) when it
    holds a valid one, else fitted (and put when there is a store)."""
    store = ms.resolve(ad, store)

    def build() -> LagState:
        state, _ = ms.load_or_fit(
            store, ad, "lag", subject(code, driver), fingerprint_inputs(ad, code, driver),
            lambda: fit_state(ad, code, driver), state_to_payload, state_from_payload,
            lambda st: train_window(ad, st), _metrics, validate_state)
        return state
    return ad.memo(("lag_state", code, driver, store is not None), build)


def analyze_lag(ad: AssetData, code: str, driver: str, store=None) -> dict:
    """Estimate how long ``code`` lags ``driver`` (a catalogue driver measured on the asset).

    ``store`` (``store.ModelStoreProtocol``, default ``ad.model_store``): the fitted state is
    loaded from it when valid, else fitted and put. Without a store the analysis is fitted in
    memory, exactly as before."""
    if driver not in SETTINGS:
        raise ValueError(f"driver must be one of {', '.join(SETTINGS)}")
    if driver not in ad.driver_sensors:
        raise ValueError(f"asset {ad.asset_id} does not measure {driver} "
                         f"(drivers: {', '.join(ad.drivers) or 'none'})")
    if ad.spec(code).role == "driver":
        raise ValueError(f"{code} measures a driver; lag applies to response instruments")
    return ad.memo(("lag", code, driver),
                   lambda: result_from_state(lag_state(ad, code, driver, store)))


def _analyze(ad: AssetData, code: str, driver: str) -> dict:
    """Fresh, unmemoised fit (no store): the result ``analyze_lag`` gives without a store."""
    return result_from_state(fit_state(ad, code, driver))
