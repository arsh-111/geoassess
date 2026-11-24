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
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy import stats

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
    for i in range(1, n):
        prev = cost[i - 1]
        diagonal = prev                                       # (i-1, j-1): same k
        vertical = np.concatenate([[np.inf], prev[:-1]])     # (i-1, j):   k-1
        best_prev = np.minimum(diagonal, vertical)
        choice = np.where(vertical < diagonal, 1, 0)
        row = cost[i]
        for k in range(min(i, max_lag), -1, -1):              # (i, j-1): k+1, same row
            left = row[k + 1] if k + 1 < width else np.inf
            if left < best_prev[k]:
                row[k], move[i, k] = dist[i, k] + left, 2
            else:
                row[k], move[i, k] = dist[i, k] + best_prev[k], choice[k]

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


def _ols_rss(design: np.ndarray, target: np.ndarray) -> float:
    coef, *_ = np.linalg.lstsq(design, target, rcond=None)
    resid = target - design @ coef
    return float(resid @ resid)


def granger_lag(x: np.ndarray, y: np.ndarray, max_lag: int, ar_order: int = 3) -> dict:
    """For each lag L, F-test whether adding x[t-L] to an AR(ar_order) model of y helps."""
    start = max(max_lag, ar_order)
    target = y[start:]
    own = np.column_stack([np.ones(len(target))]
                          + [y[start - k : len(y) - k] for k in range(1, ar_order + 1)])
    rss_restricted = _ols_rss(own, target)
    dof = len(target) - own.shape[1] - 1

    f_stats = np.empty(max_lag + 1)
    for lag in range(max_lag + 1):
        lagged_x = x[start - lag : len(x) - lag]
        rss_full = _ols_rss(np.column_stack([own, lagged_x]), target)
        f_stats[lag] = (rss_restricted - rss_full) / (rss_full / dof)
    best = int(np.argmax(f_stats))
    p_value = float(stats.f.sf(f_stats[best], 1, dof)) * (max_lag + 1)  # Bonferroni
    return {"lag": best, "f_stat": round(float(f_stats[best]), 2),
            "p_value": min(1.0, p_value), "significant": p_value < 0.01}


def ml_lag(x: np.ndarray, y: np.ndarray, max_lag: int, seed: int = 0) -> dict:
    """Gradient-boosted model of y from lagged x; the most important lag wins."""
    start = max_lag
    features = np.column_stack([x[start - k : len(x) - k] for k in range(max_lag + 1)]
                               + [y[start - 1 : len(y) - 1]])
    target = y[start:]
    import lightgbm as lgb  # imported lazily: it is the slowest import in the package

    model = lgb.LGBMRegressor(n_estimators=200, learning_rate=0.05, num_leaves=15, n_jobs=1,
                              importance_type="gain", random_state=seed, verbose=-1)
    model.fit(features, target)
    importance = np.asarray(model.feature_importances_, dtype=float)[: max_lag + 1]
    share = importance / (importance.sum() or 1.0)
    best = int(np.argmax(importance))
    return {"lag": best, "importance_share": round(float(share[best]), 3)}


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


def analyze_lag(ad: AssetData, code: str, driver: str) -> dict:
    """Estimate how long ``code`` lags ``driver`` (a catalogue driver measured on the asset)."""
    if driver not in SETTINGS:
        raise ValueError(f"driver must be one of {', '.join(SETTINGS)}")
    if driver not in ad.driver_sensors:
        raise ValueError(f"asset {ad.asset_id} does not measure {driver} "
                         f"(drivers: {', '.join(ad.drivers) or 'none'})")
    if ad.spec(code).role == "driver":
        raise ValueError(f"{code} measures a driver; lag applies to response instruments")
    return ad.memo(("lag", code, driver), lambda: _analyze(ad, code, driver))


def _analyze(ad: AssetData, code: str, driver: str) -> dict:
    settings = SETTINGS[driver]
    control = settings.control_rainfall and "rainfall" in ad.driver_sensors \
        and driver != "rainfall"
    rain = ad.driver_series("rainfall", settings.freq).fillna(0.0) if control else None
    x, y = prepare(ad.driver_series(driver, settings.freq), ad.as_series(code, settings.freq),
                   settings, rainfall=rain)
    if len(x) < 5 * settings.max_lag or np.std(x) == 0 or np.std(y) == 0:
        raise ValueError(f"not enough data for {code} vs {driver}")

    methods = {"ccf": ccf_lag(x, y, settings.max_lag),
               "dtw": dtw_lag(x, y, settings.max_lag),
               "granger": granger_lag(x, y, settings.max_lag),
               "lightgbm": ml_lag(x, y, settings.max_lag)}
    verdict = consensus({name: m["lag"] for name, m in methods.items()})
    step = settings.step_hours
    lag_h = None if verdict["lag_steps"] is None else verdict["lag_steps"] * step
    return {"code": code, "sensor_id": code, "driver": driver, "resolution": settings.freq,
            "lag_hours": lag_h, "accepted": verdict["accepted"],
            "agreement": verdict["agreement"], "agreeing_methods": verdict["agreeing_methods"],
            "methods": {name: {**m, "lag_hours": m["lag"] * step} for name, m in methods.items()},
            "n_samples": int(len(x))}
