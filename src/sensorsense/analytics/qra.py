"""Probabilistic forecast: member models combined by Quantile Regression Averaging (QRA,
Nowotarski & Weron 2015), then conformal calibration.

Members (point forecasts of y(t + h) made at origin t, h = 6..72 h on a 6-hour grid):
    persistence      y(t)
    seasonal_naive   the reading at the same hour one day earlier than the target time
    hst_baseline     y(t) - (1 - rho^(h/24)) * r(t): the HST baseline residual r of the last
                     complete day decays as AR(1) (rho from the reference period), i.e. the
                     reading relaxes toward what the loads explain
    lightgbm         gradient-boosted model of y(t + h) - y(t) on the CQR feature set
                     (``conformal.build_features``: recent changes, antecedent drivers, season)

QRA: for every horizon h and quantile tau in {0.05, 0.25, 0.5, 0.75, 0.95}, a linear quantile
regression of the observed change y(t + h) - y(t) on the members' predicted changes, solved
exactly as a linear programme with scipy ``linprog`` (HiGHS); persistence is the zero-change
member, so its weight is 1 - sum(other weights). Crossing quantiles are sorted.

Calibration: the 90 % (0.05 / 0.95) and 50 % (0.25 / 0.75) intervals are conformalised per
horizon (CQR scores E = max(q_lo - y, y - q_hi)); the 90 % interval keeps adapting with ACI
(``conformal.AdaptiveConformal``) as outcomes become known.

Chronological split: members trained on 0-50 %, QRA fitted on 50-70 %, conformal scores on
70-85 %, held-out evaluation on 85-100 % (walk-forward with ACI). The live forecast walks the
ACI state through the evaluation period before issuing intervals from the latest origin.
Evaluation: coverage, pinball loss, Winkler score (90 %), CRPS (quantile approximation
2 * mean pinball), PIT histogram (10 bins, PIT from the piecewise-linear predictive CDF) and
reliability (nominal vs observed quantile level).

Model store (kind ``forecast``, subject = sensor code): ``ForecastState`` keeps the LightGBM
member (``model_to_string`` text), the QRA coefficients per (horizon, quantile), the 50 %
conformal margins, the ACI state (90 % scores + working alpha per horizon) and the held-out
evaluation. Between refits the stored state is applied to the latest data (latest origin,
latest readings for the persistence / seasonal-naive / HST members); it is due for refit after
7 days of new data (``store.REFIT_AFTER_NEW_DAYS``), and a due state is refitted on use. The
ACI state is the one at fit time (it does not learn from outcomes after the training window).
"""

from __future__ import annotations

import heapq
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from scipy.optimize import linprog
from scipy.stats import chisquare

from . import store as ms
from ._json import iso, rnd
from .accessor import AssetData
from .conformal import (
    ALPHA,
    HORIZONS,
    STEP,
    STEP_HOURS,
    AdaptiveConformal,
    build_features,
    stack_horizons,
)
from .health import try_baseline

QUANTILES = (0.05, 0.25, 0.5, 0.75, 0.95)
MEMBERS = ("persistence", "seasonal_naive", "hst_baseline", "lightgbm")
MEMBER_DESCRIPTIONS = {
    "persistence": "latest reading carried forward",
    "seasonal_naive": "reading at the same hour one day before the target time",
    "hst_baseline": "latest reading relaxing toward the driver-corrected (HST) expectation, "
                    "AR(1) residual decay",
    "lightgbm": "gradient-boosted change model on recent changes, antecedent drivers and season",
}
SPLITS = (0.5, 0.7, 0.85)
MAX_QRA_ROWS = 600


# --------------------------------------------------------------------------- members
def member_frame(ad: AssetData, code: str) -> pd.DataFrame:
    """Stacked (origin, horizon) rows with the target change and each member's change."""
    features = build_features(ad, code)
    stacked = stack_horizons(features)
    y = features["y"]
    day = pd.Timedelta(hours=24)
    out = pd.DataFrame(index=stacked.index)
    out["horizon"] = stacked["horizon"].to_numpy()
    out["y0"] = stacked["y"].to_numpy()
    out["target"] = stacked["target"].to_numpy()
    h_td = pd.to_timedelta(out["horizon"].to_numpy() * STEP_HOURS, unit="h")
    k = np.ceil(out["horizon"].to_numpy() * STEP_HOURS / 24.0)
    seasonal_time = out.index + h_td - pd.to_timedelta(k * 24, unit="h")
    out["seasonal_naive"] = y.reindex(seasonal_time).to_numpy() - out["y0"].to_numpy()
    out["persistence"] = 0.0

    fit = try_baseline(ad, code)
    if fit is not None:
        resid = fit.frame["residual"]
        prev_day = (out.index.normalize() - day)
        r = resid.reindex(prev_day).to_numpy()
        decay = 1.0 - fit.residual_rho ** (out["horizon"].to_numpy() * STEP_HOURS / 24.0)
        out["hst_baseline"] = -decay * np.nan_to_num(r)
    else:
        out["hst_baseline"] = 0.0
    out["seasonal_naive"] = out["seasonal_naive"].fillna(0.0)
    return out, stacked


def _lgbm(seed: int = 0):
    import lightgbm as lgb

    return lgb.LGBMRegressor(n_estimators=200, learning_rate=0.05, num_leaves=15,
                             min_child_samples=30, max_bin=63, n_jobs=1, random_state=seed,
                             verbose=-1)


def _bounds(index: pd.Index) -> list[pd.Timestamp]:
    origins = index.unique().sort_values()
    return [origins[int(c * (len(origins) - 1))] for c in SPLITS]


# --------------------------------------------------------------------------- QRA
def quantile_regression(X: np.ndarray, y: np.ndarray, tau: float) -> np.ndarray:
    """Linear quantile regression (intercept in X) as an LP: min tau*u+ + (1-tau)*u-
    subject to X b + u+ - u- = y."""
    from scipy import sparse

    n, p = X.shape
    c = np.concatenate([np.zeros(p), np.full(n, tau), np.full(n, 1 - tau)])
    eye = sparse.identity(n, format="csr")
    A = sparse.hstack([sparse.csr_matrix(X), eye, -eye], format="csr")
    bounds = [(None, None)] * p + [(0, None)] * (2 * n)
    res = linprog(c, A_eq=A, b_eq=y, bounds=bounds, method="highs")
    if not res.success:
        return np.linalg.lstsq(X, y, rcond=None)[0]
    return res.x[:p]


def _design(frame: pd.DataFrame) -> np.ndarray:
    cols = [m for m in MEMBERS if m != "persistence"]
    return np.column_stack([np.ones(len(frame)), frame[cols].to_numpy()])


class QRAModel:
    def __init__(self):
        self.coef: dict[tuple[int, float], np.ndarray] = {}

    def fit(self, frame: pd.DataFrame) -> QRAModel:
        for h, g in frame.groupby("horizon"):
            if len(g) > MAX_QRA_ROWS:
                g = g.iloc[np.linspace(0, len(g) - 1, MAX_QRA_ROWS).astype(int)]
            X, y = _design(g), g["target"].to_numpy()
            for tau in QUANTILES:
                self.coef[(int(h), tau)] = quantile_regression(X, y, tau)
        return self

    def predict(self, frame: pd.DataFrame) -> np.ndarray:
        """(n, 5) predicted changes, sorted per row (no crossing)."""
        X = _design(frame)
        hs = frame["horizon"].to_numpy().astype(int)
        out = np.zeros((len(frame), len(QUANTILES)))
        for h in np.unique(hs):
            rows = hs == h
            for j, tau in enumerate(QUANTILES):
                out[rows, j] = X[rows] @ self.coef[(int(h), tau)]
        return np.sort(out, axis=1)

    def weights(self) -> dict[str, float]:
        """Median-quantile member weights averaged over horizons."""
        cols = [m for m in MEMBERS if m != "persistence"]
        w = np.mean([c[1:] for (h, tau), c in self.coef.items() if tau == 0.5], axis=0)
        out = {m: float(v) for m, v in zip(cols, w, strict=True)}
        out["persistence"] = 1.0 - float(sum(out.values()))
        return out


def _scores(q: np.ndarray, y: np.ndarray, lo: int, hi: int) -> np.ndarray:
    return np.maximum(q[:, lo] - y, y - q[:, hi])


def _margin(scores: np.ndarray, alpha: float) -> float:
    n = len(scores)
    if n == 0:
        return 0.0
    level = min(1.0, np.ceil((n + 1) * (1 - alpha)) / n)
    return float(np.quantile(scores, level, method="higher"))


# --------------------------------------------------------------------------- evaluation
def _pit(q: np.ndarray, y: np.ndarray) -> np.ndarray:
    """PIT from the piecewise-linear CDF through the 5 quantiles, linear tails to 0 / 1."""
    taus = np.array(QUANTILES)
    out = np.empty(len(y))
    for i in range(len(y)):
        qi = q[i]
        if y[i] <= qi[0]:
            spread = max(qi[1] - qi[0], 1e-9)
            out[i] = max(0.0, taus[0] - (qi[0] - y[i]) / spread * (taus[1] - taus[0]))
        elif y[i] >= qi[-1]:
            spread = max(qi[-1] - qi[-2], 1e-9)
            out[i] = min(1.0, taus[-1] + (y[i] - qi[-1]) / spread * (taus[-1] - taus[-2]))
        else:
            out[i] = float(np.interp(y[i], qi, taus))
    return out


def evaluate(q: np.ndarray, y: np.ndarray, lo90: np.ndarray, hi90: np.ndarray,
             alpha: float = ALPHA) -> dict:
    taus = np.array(QUANTILES)
    diff = y[:, None] - q
    pinball = np.mean(np.maximum(taus * diff, (taus - 1) * diff), axis=0)
    width = hi90 - lo90
    below, above = y < lo90, y > hi90
    winkler = width + (2 / alpha) * ((lo90 - y) * below + (y - hi90) * above)
    pit = _pit(q, y)
    hist = np.histogram(pit, bins=10, range=(0, 1))[0] / max(len(pit), 1)
    counts = np.histogram(pit, bins=10, range=(0, 1))[0]
    p_uniform = float(chisquare(counts).pvalue) if counts.sum() else None
    return {"coverage": round(float(np.mean(~below & ~above)), 4),
            "pinball_loss": rnd(float(np.mean(pinball))),
            "winkler_score": rnd(float(np.mean(winkler))),
            "crps": rnd(2 * float(np.mean(pinball))),
            "pit_histogram": [round(float(v), 4) for v in hist],
            "reliability": [(float(t), round(float(np.mean(y <= q[:, j])), 4))
                            for j, t in enumerate(QUANTILES)],
            "pit_uniform_p": rnd(p_uniform),
            "mean_width_90": rnd(float(np.mean(width))),
            "n_test": int(len(y))}


def _walk_aci(frame: pd.DataFrame, q: np.ndarray, aci: AdaptiveConformal
              ) -> tuple[np.ndarray, np.ndarray]:
    """Issue 90 % intervals in time order, learning from outcomes once they are known."""
    origins = frame.index.to_numpy()
    hs = frame["horizon"].to_numpy().astype(int)
    y = frame["target"].to_numpy()
    sc = _scores(q, y, 0, 4)
    lo, hi = np.empty(len(frame)), np.empty(len(frame))
    pending: list = []
    for i in np.lexsort((hs, origins)):
        now = origins[i]
        while pending and pending[0][0] <= now:
            _, _, h, s_, used = heapq.heappop(pending)
            aci.update(h, s_, used)
        m = aci.margin(hs[i])
        lo[i], hi[i] = q[i, 0] - m, q[i, 4] + m
        heapq.heappush(pending, (now + np.timedelta64(int(hs[i]) * STEP_HOURS, "h"), int(i),
                                 int(hs[i]), float(sc[i]), m))
    return lo, hi


# --------------------------------------------------------------------------- pipeline
def fit_pipeline(ad: AssetData, code: str, alpha: float = ALPHA) -> dict:
    def build() -> dict:
        members, stacked = member_frame(ad, code)
        if members.index.nunique() < 200:
            raise ValueError(f"not enough data to forecast {code}")
        b1, b2, b3 = _bounds(members.index)
        idx = members.index
        tr, qf, cal, te = idx < b1, (idx >= b1) & (idx < b2), (idx >= b2) & (idx < b3), idx >= b3
        cols = [c for c in stacked.columns if c != "target"]
        model = _lgbm().fit(stacked.loc[tr, cols], stacked.loc[tr, "target"])
        members["lightgbm"] = model.predict(stacked[cols])
        qra = QRAModel().fit(members[qf])
        q_cal = qra.predict(members[cal])
        y_cal = members.loc[cal, "target"].to_numpy()
        hs_cal = members.loc[cal, "horizon"].to_numpy().astype(int)
        s90 = _scores(q_cal, y_cal, 0, 4)
        s50 = _scores(q_cal, y_cal, 1, 3)
        m50 = {int(h): _margin(s50[hs_cal == h], 0.5) for h in np.unique(hs_cal)}
        scores90 = {int(h): s90[hs_cal == h] for h in np.unique(hs_cal)}
        test = members[te]
        q_te = qra.predict(test)
        aci = AdaptiveConformal(scores90, alpha)
        lo90, hi90 = _walk_aci(test, q_te, aci)
        y_te = test["target"].to_numpy()
        hs_te = test["horizon"].to_numpy().astype(int)
        q_cal_te = q_te.copy()
        q_cal_te[:, 0], q_cal_te[:, 4] = lo90, hi90
        mm = np.array([m50.get(int(h), 0.0) for h in hs_te])
        q_cal_te[:, 1] -= mm
        q_cal_te[:, 3] += mm
        q_cal_te = np.sort(q_cal_te, axis=1)
        ev = evaluate(q_cal_te, y_te, q_cal_te[:, 0], q_cal_te[:, 4], alpha)
        ev["raw_qra_coverage"] = round(float(np.mean((y_te >= q_te[:, 0])
                                                     & (y_te <= q_te[:, 4]))), 4)
        # member skill per horizon (MAE of the point change) for the synthesis checks
        skill = {}
        for m in MEMBERS:
            err = np.abs(test[m].to_numpy() - y_te)
            skill[m] = {int(h) * STEP_HOURS: rnd(float(err[hs_te == h].mean()))
                        for h in np.unique(hs_te)}
        ev["member_mae_by_horizon_hours"] = skill
        ev["test_start"] = iso(test.index.min())
        return {"model": model, "qra": qra, "aci": aci, "m50": m50, "evaluation": ev,
                "cols": cols, "n_samples": int(len(members))}
    return ad.memo(("qra_pipeline", code, alpha), build)


# --------------------------------------------------------------------------- model state
SCHEMA_VERSION = 1


@dataclass
class ForecastState:
    """Fitted forecast of one instrument (model store kind ``forecast``): the LightGBM member
    (``model_to_string`` text), QRA coefficients per (horizon, quantile), the split-conformal
    50 % margins, the adaptive (ACI) 90 % state after the evaluation walk and the held-out
    evaluation. Applying it to the latest data gives the forecast (``_forecast``)."""
    code: str
    alpha: float
    cols: list[str]
    booster: str
    coef: dict[tuple[int, float], np.ndarray]
    m50: dict[int, float]
    aci_scores: dict[int, np.ndarray]
    aci_alpha_t: dict[int, float]
    aci_gamma: float
    aci_window: int
    evaluation: dict
    n_samples: int
    train_end: str | None = None
    loaded: bool = field(default=False, repr=False, compare=False)   # came from a store
    _pipe: dict | None = field(default=None, repr=False, compare=False)

    def pipeline(self) -> dict:
        """What ``_forecast`` applies: booster, QRA model, ACI state, margins, columns."""
        if self._pipe is None:
            qra = QRAModel()
            qra.coef = {k: np.asarray(v, dtype=float) for k, v in self.coef.items()}
            aci = AdaptiveConformal({h: np.asarray(v, dtype=float)
                                     for h, v in self.aci_scores.items()},
                                    self.alpha, self.aci_gamma, self.aci_window)
            aci.alpha_t = {int(h): float(v) for h, v in self.aci_alpha_t.items()}
            self._pipe = {"model": ms.booster_from_array(ms.text_to_array(self.booster)),
                          "qra": qra, "aci": aci, "m50": dict(self.m50),
                          "evaluation": self.evaluation, "cols": list(self.cols)}
        return self._pipe


def _json_clean(obj):
    """JSON types only (tuples -> lists, non-finite floats -> None)."""
    if isinstance(obj, dict):
        return {str(k): _json_clean(v) for k, v in obj.items()}
    if isinstance(obj, list | tuple):
        return [_json_clean(v) for v in obj]
    if isinstance(obj, bool | np.bool_):
        return bool(obj)
    if isinstance(obj, int | np.integer):
        return int(obj)
    if isinstance(obj, float | np.floating):
        return float(obj) if np.isfinite(float(obj)) else None
    return obj


def _evaluation_from_json(ev: dict) -> dict:
    """Stored evaluation -> the in-memory form (horizon keys of the member MAE are ints)."""
    out = dict(ev)
    mae = out.get("member_mae_by_horizon_hours")
    if isinstance(mae, dict):
        out["member_mae_by_horizon_hours"] = {m: {int(h): v for h, v in d.items()}
                                              for m, d in mae.items()}
    return out


def fit_state(ad: AssetData, code: str, alpha: float = ALPHA) -> ForecastState:
    pipe = fit_pipeline(ad, code, alpha)
    aci = pipe["aci"]
    last = ms.last_reading(ad, inputs_of(ad, code))
    return ForecastState(
        code=code, alpha=float(alpha), cols=list(pipe["cols"]),
        booster=pipe["model"].booster_.model_to_string(),
        coef={k: np.asarray(v, dtype=float) for k, v in pipe["qra"].coef.items()},
        m50={int(h): float(v) for h, v in pipe["m50"].items()},
        aci_scores={int(h): np.asarray(v, dtype=float) for h, v in aci.scores.items()},
        aci_alpha_t={int(h): float(v) for h, v in aci.alpha_t.items()},
        aci_gamma=float(aci.gamma), aci_window=int(aci.window),
        evaluation=_evaluation_from_json(_json_clean(pipe["evaluation"])),
        n_samples=int(pipe["n_samples"]),
        train_end=None if last is None else pd.Timestamp(last).isoformat())


def state_to_payload(state: ForecastState) -> tuple[dict, dict[str, np.ndarray]]:
    horizons = sorted({h for h, _ in state.coef})
    coef = np.stack([np.stack([state.coef[(h, tau)] for tau in QUANTILES]) for h in horizons])
    aci_h = sorted(state.aci_scores)
    meta = {"code": state.code, "alpha": state.alpha, "cols": state.cols,
            "quantiles": list(QUANTILES), "horizons": horizons,
            "m50": {str(h): v for h, v in state.m50.items()}, "aci_horizons": aci_h,
            "aci_gamma": state.aci_gamma, "aci_window": state.aci_window,
            "evaluation": _json_clean(state.evaluation), "n_samples": state.n_samples,
            "train_end": state.train_end}
    arrays = {"qra_coef": coef.astype(np.float64),
              "aci_alpha_t": np.array([state.aci_alpha_t[h] for h in aci_h], dtype=np.float64),
              "booster_lightgbm": ms.text_to_array(state.booster)}
    for h in aci_h:
        arrays[f"aci_scores_{h}"] = np.asarray(state.aci_scores[h], dtype=np.float64)
    return ms.json_safe(meta), arrays


def state_from_payload(meta: dict, arrays: dict[str, np.ndarray]) -> ForecastState:
    if [float(q) for q in meta["quantiles"]] != list(QUANTILES):
        raise ValueError("stored forecast has other quantiles")
    coef = np.asarray(arrays["qra_coef"], dtype=float)
    horizons = [int(h) for h in meta["horizons"]]
    aci_h = [int(h) for h in meta["aci_horizons"]]
    alpha_t = np.asarray(arrays["aci_alpha_t"], dtype=float)
    return ForecastState(
        code=meta["code"], alpha=float(meta["alpha"]), cols=list(meta["cols"]),
        booster=ms.array_to_text(arrays["booster_lightgbm"]),
        coef={(h, tau): coef[i, j].copy() for i, h in enumerate(horizons)
              for j, tau in enumerate(QUANTILES)},
        m50={int(h): float(v) for h, v in meta["m50"].items()},
        aci_scores={h: np.asarray(arrays[f"aci_scores_{h}"], dtype=float) for h in aci_h},
        aci_alpha_t={h: float(alpha_t[i]) for i, h in enumerate(aci_h)},
        aci_gamma=float(meta["aci_gamma"]), aci_window=int(meta["aci_window"]),
        evaluation=_evaluation_from_json(meta["evaluation"]),
        n_samples=int(meta["n_samples"]), train_end=meta.get("train_end"))


def validate_state(state: ForecastState) -> None:
    """Raise ``store.InvalidState`` unless ``state`` is complete: QRA coefficients for every
    (horizon, quantile), finite conformal scores / margins / working alphas, a LightGBM model
    whose features are the stored columns."""
    ms.need(isinstance(state, ForecastState), "not a ForecastState")
    p = len(ms.need_codes(state.cols, "cols"))
    ms.need(p > 0, "no feature columns")
    ms.need_float(state.alpha, "alpha")
    ms.need(isinstance(state.coef, dict)
            and set(state.coef) == {(h, t) for h in HORIZONS for t in QUANTILES}, "qra coef")
    for k, c in state.coef.items():
        ms.need_array(c, f"qra_coef{k}", 1, "f", (len(MEMBERS),), finite=True)
    ms.need(isinstance(state.m50, dict) and len(state.m50) > 0, "m50")
    for h, v in state.m50.items():
        ms.need_float(v, f"m50[{h}]")
    ms.need(isinstance(state.aci_scores, dict) and set(state.aci_scores) == set(HORIZONS)
            and set(state.aci_alpha_t) == set(HORIZONS), "aci horizons")
    for h, v in state.aci_scores.items():
        ms.need_array(v, f"aci_scores_{h}", 1, "f", finite=True, min_size=1)
        ms.need_float(state.aci_alpha_t[h], f"aci_alpha_t[{h}]")
    ms.need_float(state.aci_gamma, "aci_gamma")
    ms.need(isinstance(state.aci_window, int) and state.aci_window > 0, "aci_window")
    ms.need(isinstance(state.evaluation, dict) and "coverage" in state.evaluation, "evaluation")
    ms.need(isinstance(state.booster, str) and state.booster.startswith("tree"), "booster")
    ms.need(state.pipeline()["model"].num_feature() == p, "booster features != cols")


def inputs_of(ad: AssetData, code: str) -> list[str]:
    """Instruments the forecast fit reads: the sensor and every driver instrument."""
    return sorted({code, *ad.driver_sensors.values()})


def fingerprint_inputs(ad: AssetData, code: str, alpha: float = ALPHA) -> dict:
    hyper = {"alpha": float(alpha), "quantiles": list(QUANTILES), "splits": list(SPLITS),
             "horizons": list(HORIZONS), "step": STEP, "max_qra_rows": MAX_QRA_ROWS,
             "lgbm": _lgbm().get_params()}
    return ms.fingerprint_inputs(ad, "forecast", code, SCHEMA_VERSION, _json_clean(hyper),
                                 inputs=inputs_of(ad, code))


def train_window(ad: AssetData, state: ForecastState) -> dict:
    """Every reading of the inputs up to the day of the last one read, plus the refit rule
    (``refit_after_days`` = 7 days of new data, ``refit_due_at`` in data time)."""
    end = state.train_end or ad.data_range()[1]
    tw = ms.make_train_window(ad, inputs_of(ad, state.code), None, end, state.n_samples)
    return ms.with_refit_rule("forecast", tw)


def _metrics(state: ForecastState) -> dict:
    ev = state.evaluation
    return {k: ev[k] for k in ("coverage", "pinball_loss", "winkler_score", "crps")
            if isinstance(ev.get(k), int | float)}


def forecast_state(ad: AssetData, code: str, alpha: float = ALPHA, store=None,
                   refit: bool = False) -> ForecastState:
    """Fitted forecast state: loaded from ``store`` (default ``ad.model_store``) when it holds a
    valid one (``validate_state``) that is not due for refit (``store.refit_due``: 7 days of new
    data after its training window), else fitted (and put when there is a store). ``refit``:
    ignore the stored state (it could not be applied)."""
    store = ms.resolve(ad, store)
    if store is None or float(alpha) != ALPHA:
        return ad.memo(("forecast_state", code, alpha, False),
                       lambda: fit_state(ad, code, alpha))

    def build() -> ForecastState:
        inputs = fingerprint_inputs(ad, code, alpha)
        got = None if refit else ms.load_payload(store, ad, "forecast", code, inputs)
        try:
            if got is not None and not ms.refit_due(
                    "forecast", got[0].get("train_window"),
                    ms.last_reading(ad, inputs["inputs"])):
                loaded = state_from_payload(got[0]["state"], got[1])
                validate_state(loaded)
                loaded.loaded = True
                return loaded
        except Exception:  # noqa: BLE001 - malformed / incomplete state -> refit, never crash
            pass
        state = fit_state(ad, code, alpha)
        body, arrays = state_to_payload(state)
        ms.save(store, "forecast", code, inputs, body, arrays, train_window(ad, state),
                _metrics(state))
        return state
    return ad.memo(("forecast_state", code, alpha, "refit" if refit else True), build)


def forecast(ad: AssetData, code: str, horizon_hours: int = 72, alpha: float = ALPHA,
             store=None) -> dict:
    """schemas.Forecast: QRA quantiles with conformal calibration from the latest origin.

    ``store`` (default ``ad.model_store``): the fitted state is loaded from it between refits
    and applied to the latest data; without a store it is fitted in memory."""
    if ad.spec(code).role == "driver":
        raise ValueError(f"{code} measures a driver; forecasts apply to response instruments")
    horizon_hours = int(horizon_hours)
    return ad.memo(("qra_forecast", code, horizon_hours, alpha),
                   lambda: _forecast(ad, code, horizon_hours, alpha, store))


def _forecast(ad: AssetData, code: str, horizon_hours: int, alpha: float,
              store=None) -> dict:
    state = forecast_state(ad, code, alpha, store)
    try:
        return _apply(ad, code, horizon_hours, alpha, state.pipeline())
    except Exception:
        if not state.loaded:
            raise
    # a stored state that cannot be applied counts as a miss: refit and put
    state = forecast_state(ad, code, alpha, store, refit=True)
    return _apply(ad, code, horizon_hours, alpha, state.pipeline())


def _apply(ad: AssetData, code: str, horizon_hours: int, alpha: float, pipe: dict) -> dict:
    """The forecast from the latest origin with a fitted (or stored) pipeline."""
    features = build_features(ad, code)
    origin = features.dropna().iloc[[-1]]
    t0 = origin.index[0]
    y0 = float(origin["y"].iloc[0])
    steps = [h for h in HORIZONS if h * STEP_HOURS <= max(STEP_HOURS, horizon_hours)]
    rows = pd.concat([origin.assign(horizon=h) for h in steps])
    mem = pd.DataFrame(index=rows.index)
    mem["horizon"] = steps
    mem["persistence"] = 0.0
    y = features["y"]
    seas = []
    for h in steps:
        k = int(np.ceil(h * STEP_HOURS / 24.0))
        ts = t0 + pd.Timedelta(hours=h * STEP_HOURS - 24 * k)
        v = y.get(ts, np.nan)
        seas.append(0.0 if not np.isfinite(v) else float(v) - y0)
    mem["seasonal_naive"] = seas
    fit = try_baseline(ad, code)
    r = 0.0
    if fit is not None:
        prev = fit.frame["residual"].loc[: t0.normalize() - pd.Timedelta(days=1)]
        r = float(prev.iloc[-1]) if len(prev) else 0.0
        rho = fit.residual_rho
    else:
        rho = 1.0
    mem["hst_baseline"] = [-(1 - rho ** (h * STEP_HOURS / 24.0)) * r for h in steps]
    mem["lightgbm"] = pipe["model"].predict(rows[pipe["cols"]])
    q = pipe["qra"].predict(mem)
    points = []
    for i, h in enumerate(steps):
        m90 = pipe["aci"].margin(h)
        m50 = pipe["m50"].get(h, 0.0)
        qs = np.sort(np.array([q[i, 0] - m90, q[i, 1] - m50, q[i, 2], q[i, 3] + m50,
                               q[i, 4] + m90]) + y0)
        points.append({"timestamp": iso(t0 + pd.Timedelta(hours=h * STEP_HOURS)),
                       "horizon_hours": h * STEP_HOURS, "yhat": round(float(qs[2]), 4),
                       "lower": round(float(qs[0]), 4), "upper": round(float(qs[4]), 4),
                       "quantiles": {f"{t:.2f}": round(float(v), 4)
                                     for t, v in zip(QUANTILES, qs, strict=True)}})
    w = pipe["qra"].weights()
    ev = pipe["evaluation"]
    contract_ev = {k: ev[k] for k in ("coverage", "pinball_loss", "winkler_score", "crps",
                                      "pit_histogram", "reliability")}
    return {"code": code, "sensor_id": code,
            "method": "QRA (persistence, seasonal-naive, HST baseline, LightGBM) + conformal "
                      "calibration (adaptive 90 %, split 50 %)",
            "coverage_target": 1 - alpha, "origin": iso(t0), "latest": round(y0, 4),
            "points": points,
            "members": [{"name": m, "description": MEMBER_DESCRIPTIONS[m],
                         "weight": round(w[m], 4)} for m in MEMBERS],
            "evaluation": contract_ev,
            "evaluation_detail": {k: v for k, v in ev.items() if k not in contract_ev},
            "history": [{"timestamp": iso(t), "value": round(float(v), 4)}
                        for t, v in ad.as_series(code, STEP).dropna().tail(28).items()]}
