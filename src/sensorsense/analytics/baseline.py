"""Driver-corrected baseline: what each instrument *should* read given the loads.

An HST-style model (Hydrostatic + Seasonal + Time), the standard statistical model in dam
surveillance, generalised to every driver an asset measures:

    expected = hydrostatic(water level, smoothed at several time scales)
             + rainfall(antecedent rainfall indices)
             + seasonal(annual harmonics, standing in for thermal effects)
             + time(linear trend: normal creep / consolidation)
             + excavation(excavation progress, smoothed, and its recent advance)
             + traffic(traffic intensity, smoothed, and cumulative traffic)

It is fitted on a *reference period* (the first year by default) when behaviour is assumed
normal. Afterwards the residual (observed - expected) is what the instrument does that the
loads cannot explain, which is what health checks, changepoints and RCA look at.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from . import store as ms
from .accessor import AssetData

FILTER_DAYS = (1, 3, 7, 15, 30)   # exponential smoothing time constants
REFERENCE_DAYS = 365
MIN_DAYS = 60                     # fewer daily observations -> no baseline
GROUPS = ("hydrostatic", "rainfall", "seasonal", "time", "excavation", "traffic")
GROUP_DRIVER = {"hydrostatic": "water_level", "rainfall": "rainfall",
                "excavation": "excavation", "traffic": "traffic"}
# instruments with a real time-dependent term (creep, consolidation)
CREEPING_KINDS = {"inclinometer", "gnss", "prism", "extensometer", "settlement_point",
                  "convergence", "inclinometer_profile"}
# Seasonal (thermal) term: joints open and close with temperature and soil dries in summer.
# Embankment displacement is not thermally driven, and a seasonal term next to a time term over
# one reference year makes the two confounded.
THERMAL_KINDS = {"joint_meter", "soil_moisture", "strain_gauge", "tiltmeter"}


# Instruments that measure a dynamic response (vibration) depend on the current load intensity
# only; cumulative load features would act as a hidden time trend for them.
DYNAMIC_KINDS = {"vibration"}
CUMULATIVE_FEATURES = {"ex_ewm1", "ex_ewm7", "ex_ewm30", "tr_cum"}


def load_groups_for(ad: AssetData, code: str) -> tuple[str, ...]:
    """Which model terms apply to an instrument, from its physics and the asset's drivers."""
    s = ad.spec(code)
    drivers = set(ad.drivers_of(code))
    present = set(ad.driver_sensors)
    groups = []
    if "water_level" in present and ("water_level" in drivers or (
            s.kind in CREEPING_KINDS and ad.asset_type in ("dam", "lake"))):
        groups.append("hydrostatic")
    if "rainfall" in drivers:
        groups.append("rainfall")
    if "temperature" in drivers or s.kind in THERMAL_KINDS:
        groups.append("seasonal")
    # A linear time term next to excavation progress is confounded with it (both grow during
    # construction) and extrapolates construction-rate "creep" after excavation stops.
    # Likewise cumulative traffic (consolidation under traffic) replaces the time term.
    if s.kind in CREEPING_KINDS and not drivers & {"excavation", "traffic"}:
        groups.append("time")
    if "excavation" in drivers:
        groups.append("excavation")
    if "traffic" in drivers:
        groups.append("traffic")
    return tuple(groups) or ("seasonal",)


def _ewm(series: pd.Series, days: float) -> pd.Series:
    return series.ewm(alpha=1 - np.exp(-1 / days), adjust=False).mean()


def _design(drivers: pd.DataFrame, index: pd.DatetimeIndex,
            constants: dict | None = None
            ) -> tuple[pd.DataFrame, dict[str, list[str]], dict]:
    """``design_matrix`` plus the record-level constants it used (water-level mean, traffic
    total, time origin). With ``constants`` given (a stored fit) those are used instead, so
    readings appended after the training window cannot shift the features of a stored model."""
    drivers = drivers.reindex(index).interpolate(limit_direction="both")
    feats: dict[str, pd.Series] = {}
    groups: dict[str, list[str]] = {g: [] for g in GROUPS}
    used = {"level_mean": None, "traffic_total": None, "origin": index[0]}

    if "water_level" in drivers:
        c = float(drivers["water_level"].mean()) if constants is None \
            else constants["level_mean"]
        used["level_mean"] = c
        level = drivers["water_level"] - c
        for d in FILTER_DAYS:
            feats[f"h_ewm{d}"] = _ewm(level, d)
            groups["hydrostatic"].append(f"h_ewm{d}")
        feats["h_sq"] = _ewm(level, 3) ** 2      # mild non-linearity of the hydrostatic load
        groups["hydrostatic"].append("h_sq")

    if "rainfall" in drivers:
        for d in FILTER_DAYS:
            feats[f"rain_ewm{d}"] = _ewm(drivers["rainfall"].fillna(0.0), d)
            groups["rainfall"].append(f"rain_ewm{d}")

    doy = 2 * np.pi * index.day_of_year.to_numpy() / 365.25
    for k in (1, 2):
        feats[f"sin{k}"] = pd.Series(np.sin(k * doy), index)
        feats[f"cos{k}"] = pd.Series(np.cos(k * doy), index)
        groups["seasonal"] += [f"sin{k}", f"cos{k}"]

    origin = index[0] if constants is None else constants["origin"]
    used["origin"] = origin
    feats["t_years"] = pd.Series((index - origin) / pd.Timedelta(days=365.25), index)
    groups["time"].append("t_years")

    if "excavation" in drivers:
        ex = drivers["excavation"]
        for d in (1, 7, 30):
            feats[f"ex_ewm{d}"] = _ewm(ex, d)
            groups["excavation"].append(f"ex_ewm{d}")
        feats["ex_adv7"] = (ex - ex.shift(7)).fillna(0.0)
        groups["excavation"].append("ex_adv7")

    if "traffic" in drivers:
        tr = drivers["traffic"]
        for d in (1, 7, 30):
            feats[f"tr_ewm{d}"] = _ewm(tr, d)
            groups["traffic"].append(f"tr_ewm{d}")
        total = (float(tr.sum()) or 1.0) if constants is None else constants["traffic_total"]
        used["traffic_total"] = total
        feats["tr_cum"] = tr.cumsum() / total
        groups["traffic"].append("tr_cum")
    return pd.DataFrame(feats), {g: m for g, m in groups.items() if m}, used


def design_matrix(drivers: pd.DataFrame,
                  index: pd.DatetimeIndex | None = None
                  ) -> tuple[pd.DataFrame, dict[str, list[str]]]:
    """Daily features from the driver frame (columns = driver names present on the asset)."""
    if index is None:
        index = drivers.index
    X, groups, _ = _design(drivers, index)
    return X, groups


def ridge_fit(X: np.ndarray, y: np.ndarray, alpha: float = 1.0) -> tuple[np.ndarray, float]:
    """Ridge regression on standardised features (intercept not penalised)."""
    y_mean = y.mean()
    A = X.T @ X + alpha * np.eye(X.shape[1])
    coef = np.linalg.solve(A, X.T @ (y - y_mean))
    return coef, float(y_mean - X.mean(axis=0) @ coef)


@dataclass
class BaselineFit:
    code: str
    frame: pd.DataFrame             # observed, expected, residual, contribution_<group>
    reference_end: pd.Timestamp
    residual_sigma: float           # robust std of the residual over the reference period
    residual_rho: float             # lag-1 autocorrelation of the reference residual
    r2_reference: float
    groups: tuple[str, ...] = ()

    @property
    def sensor_id(self) -> str:     # backwards-compatible name
        return self.code

    def residual_z(self) -> pd.Series:
        return self.frame["residual"] / self.residual_sigma


# =========================================================================== fitted state
SCHEMA_VERSION = 1
HYPER = {"reference_days": REFERENCE_DAYS, "filter_days": list(FILTER_DAYS),
         "min_days": MIN_DAYS, "ridge_alpha": 1.0}


@dataclass
class BaselineState:
    """Fitted parameters of one instrument's baseline (model store kind ``baseline``)."""
    code: str
    cols: list[str]                         # feature columns, in model order
    groups: dict[str, list[str]]            # load group -> its feature columns
    feat_mean: np.ndarray                   # standardisation of the features (reference)
    feat_std: np.ndarray
    coef: np.ndarray
    intercept: float
    reference_end: pd.Timestamp
    train_start: pd.Timestamp               # first day of the design frame
    residual_sigma: float
    residual_rho: float
    r2_reference: float
    design: dict                            # level_mean, traffic_total, origin
    n_reference: int = 0
    # cross-validated residuals inside the reference period (``cv_residuals``)
    cv_index: np.ndarray | None = None      # int64 ns
    cv_values: np.ndarray | None = None
    folds: int = 0
    buffer_days: int = 0
    extra: dict = field(default_factory=dict)


def _prepare(ad: AssetData, code: str, reference_days: int = REFERENCE_DAYS,
             groups_used: tuple[str, ...] | None = None, state: BaselineState | None = None
             ) -> tuple[pd.DataFrame, list[str], dict[str, list[str]], pd.Timestamp, dict]:
    """Daily design frame (features + ``observed``), feature columns, groups used, the end
    of the reference period and the design constants of one instrument. With ``state`` the
    stored columns, constants and reference end are used."""
    if ad.spec(code).role == "driver":
        raise ValueError(f"{code} is a driver, not a response instrument")
    observed = ad.as_series(code, "D").dropna()
    if len(observed) < MIN_DAYS:
        raise ValueError(f"not enough data for a baseline of {code} "
                         f"({len(observed)} days, need {MIN_DAYS})")
    drivers = ad.driver_frame("D")
    index = observed.index if drivers.empty else drivers.index.union(observed.index)
    # the design matrix depends only on the asset's drivers and the day index, which most
    # instruments share: memoise it per asset data version (identical result)
    key = ("design_matrix", hashlib.sha1(index.asi8.tobytes()).hexdigest())
    consts = None
    if state is not None:
        consts = state.design
        key = key + (consts["level_mean"], consts["traffic_total"], consts["origin"].value)
    X, groups, used = ad.memo(key, lambda: _design(
        drivers if not drivers.empty else pd.DataFrame(index=index), index, consts))
    if state is not None:
        X = X[state.cols]
        frame = X.join(observed.rename("observed"), how="inner").dropna()
        if len(frame) < MIN_DAYS:
            raise ValueError(f"not enough overlapping driver data for {code}")
        return frame, list(state.cols), state.groups, state.reference_end, used
    groups_used = tuple(g for g in (groups_used or load_groups_for(ad, code)) if g in groups) \
        or ("seasonal",)
    kind = ad.spec(code).kind
    drop = set()
    if kind in DYNAMIC_KINDS:            # respond to load intensity, not its history
        drop |= CUMULATIVE_FEATURES
    if kind not in CREEPING_KINDS:       # cumulative traffic = consolidation, a creep process
        drop.add("tr_cum")
    if drop:
        groups = {g: [c for c in m if c not in drop] for g, m in groups.items()}
        groups_used = tuple(g for g in groups_used if groups[g]) or ("seasonal",)
    keep = [c for g in groups_used for c in groups[g]]
    X, groups = X[keep], {g: groups[g] for g in groups_used}

    frame = X.join(observed.rename("observed"), how="inner").dropna()
    if len(frame) < MIN_DAYS:
        raise ValueError(f"not enough overlapping driver data for {code}")
    span_days = (frame.index[-1] - frame.index[0]) / pd.Timedelta(days=1)
    ref_days = min(reference_days, max(MIN_DAYS, 0.6 * span_days))
    reference_end = frame.index[0] + pd.Timedelta(days=ref_days)
    return frame, list(X.columns), groups, reference_end, used


def _fit_predict(train: pd.DataFrame, test: pd.DataFrame, cols: list[str]
                 ) -> tuple[pd.Series, pd.DataFrame, pd.Series]:
    """Ridge fit on ``train`` (standardised with train statistics), prediction on ``test``.
    Returns the prediction, the standardised test features and the coefficients."""
    mean, std = _standardisation(train, cols)
    coef_arr, intercept = ridge_fit(((train[cols] - mean) / std).to_numpy(),
                                    train["observed"].to_numpy())
    return _predict(test, cols, mean, std, coef_arr, intercept)


def _standardisation(train: pd.DataFrame, cols: list[str]) -> tuple[pd.Series, pd.Series]:
    return train[cols].mean(), train[cols].std().replace(0, 1.0).fillna(1.0)


def _predict(test: pd.DataFrame, cols: list[str], mean: pd.Series, std: pd.Series,
             coef_arr: np.ndarray, intercept: float
             ) -> tuple[pd.Series, pd.DataFrame, pd.Series]:
    Z = (test[cols] - mean) / std
    coef = pd.Series(coef_arr, index=cols)
    return Z @ coef + intercept, Z, coef


def _output(frame: pd.DataFrame, groups: dict[str, list[str]], expected: pd.Series,
            Z: pd.DataFrame, coef: pd.Series) -> pd.DataFrame:
    out = pd.DataFrame(index=frame.index)
    out["observed"] = frame["observed"]
    out["expected"] = expected
    out["residual"] = out["observed"] - out["expected"]
    for g, members in groups.items():  # additive contribution of each load group
        out[f"contribution_{g}"] = Z[members] @ coef[members]
    return out


def _cv_fill(frame: pd.DataFrame, cols: list[str], reference_end: pd.Timestamp,
             resid: pd.Series, folds: int, buffer_days: int) -> pd.Series:
    """Replace the reference-period residuals by blocked cross-validated ones (in place)."""
    ref_pos = np.flatnonzero(np.asarray(frame.index <= reference_end))
    n = len(ref_pos)
    edges = np.linspace(0, n, folds + 1).astype(int)
    for a, b in zip(edges[:-1], edges[1:], strict=True):
        train = np.ones(n, dtype=bool)
        train[max(0, a - buffer_days):min(n, b + buffer_days)] = False
        if train.sum() < MIN_DAYS or b <= a:
            continue
        ref = frame.iloc[ref_pos]
        pred, _, _ = _fit_predict(ref.iloc[train], ref.iloc[a:b], cols)
        resid.iloc[ref_pos[a:b]] = ref["observed"].iloc[a:b] - pred
    return resid


def _fit(ad: AssetData, code: str, reference_days: int = REFERENCE_DAYS,
         groups_used: tuple[str, ...] | None = None, cv: bool = False,
         folds: int = 0, buffer_days: int = 0) -> tuple[BaselineState, BaselineFit]:
    frame, cols, groups, reference_end, used = _prepare(ad, code, reference_days, groups_used)
    ref = frame.loc[:reference_end]
    mean, std = _standardisation(ref, cols)
    coef_arr, intercept = ridge_fit(((ref[cols] - mean) / std).to_numpy(),
                                    ref["observed"].to_numpy())
    expected, Z, coef = _predict(frame, cols, mean, std, coef_arr, intercept)
    out = _output(frame, groups, expected, Z, coef)

    ref_resid = out.loc[:reference_end, "residual"]
    sigma = float(1.4826 * np.median(np.abs(ref_resid - ref_resid.median())))
    rho = float(np.clip(np.nan_to_num(ref_resid.autocorr(1)), 0.0, 0.99))
    ss_tot = float(((ref["observed"] - ref["observed"].mean()) ** 2).sum())
    r2 = 1 - float((ref_resid ** 2).sum()) / ss_tot if ss_tot else 0.0
    state = BaselineState(code, list(cols), {g: list(m) for g, m in groups.items()},
                          mean.to_numpy(dtype=float), std.to_numpy(dtype=float),
                          np.asarray(coef_arr, dtype=float), float(intercept),
                          pd.Timestamp(reference_end), pd.Timestamp(frame.index[0]),
                          max(sigma, 1e-6), round(rho, 3), round(r2, 3), used,
                          n_reference=len(ref))
    if cv:
        resid = _cv_fill(frame, cols, reference_end, frame["observed"] - expected, folds,
                         buffer_days)
        ref_idx = resid.index[resid.index <= reference_end]
        state.cv_index = ref_idx.asi8.astype(np.int64)
        state.cv_values = resid.loc[ref_idx].to_numpy(dtype=float)
        state.folds, state.buffer_days = folds, buffer_days
    fit = BaselineFit(code, out, reference_end, max(sigma, 1e-6), round(rho, 3), round(r2, 3),
                      tuple(groups))
    return state, fit


def fit_state(ad: AssetData, code: str, cv: bool = True) -> BaselineState:
    """Fit the baseline of ``code`` (default reference) and, with ``cv``, its cross-validated
    reference residuals: everything the model store keeps for kind ``baseline``."""
    return _fit(ad, code, cv=cv, folds=CV_FOLDS, buffer_days=CV_BUFFER_DAYS)[0]


def _state_frame(ad: AssetData, state: BaselineState
                 ) -> tuple[pd.DataFrame, pd.Series, pd.DataFrame, pd.Series]:
    """Design frame and prediction of a state (memoised per state object; read-only)."""
    def build():
        frame, cols, _, _, _ = _prepare(ad, state.code, state=state)
        mean = pd.Series(state.feat_mean, index=cols)
        std = pd.Series(state.feat_std, index=cols)
        expected, Z, coef = _predict(frame, cols, mean, std, state.coef, state.intercept)
        return frame, expected, Z, coef, state
    return ad.memo(("baseline_state_frame", state.code, id(state)), build)[:4]


def apply_state(ad: AssetData, state: BaselineState) -> BaselineFit:
    """The baseline over the whole current record from a fitted (e.g. stored) state."""
    frame, expected, Z, coef = _state_frame(ad, state)
    out = _output(frame, state.groups, expected, Z, coef)
    return BaselineFit(state.code, out, state.reference_end, state.residual_sigma,
                       state.residual_rho, state.r2_reference, tuple(state.groups))


def cv_from_state(ad: AssetData, state: BaselineState) -> pd.Series:
    """``cv_residuals`` from a state fitted with ``cv=True``."""
    if state.cv_index is None:
        raise ValueError("state has no cross-validated residuals")
    frame, expected, _, _ = _state_frame(ad, state)
    resid = frame["observed"] - expected
    pos = frame.index.get_indexer(pd.DatetimeIndex(state.cv_index.astype("datetime64[ns]")))
    ok = pos >= 0
    resid.iloc[pos[ok]] = state.cv_values[ok]
    return resid


# --------------------------------------------------------------------------- serialisation
def state_to_payload(state: BaselineState) -> tuple[dict, dict[str, np.ndarray]]:
    d = state.design
    body = {"code": state.code, "cols": state.cols, "groups": state.groups,
            "intercept": state.intercept, "reference_end": int(state.reference_end.value),
            "train_start": int(state.train_start.value),
            "residual_sigma": state.residual_sigma, "residual_rho": state.residual_rho,
            "r2_reference": state.r2_reference, "origin": int(pd.Timestamp(d["origin"]).value),
            "has_level": d["level_mean"] is not None,
            "has_traffic": d["traffic_total"] is not None, "n_reference": state.n_reference,
            "folds": state.folds, "buffer_days": state.buffer_days,
            "has_cv": state.cv_index is not None}
    arrays = {"feat_mean": state.feat_mean, "feat_std": state.feat_std, "coef": state.coef,
              "design": np.array([np.nan if d["level_mean"] is None else d["level_mean"],
                                  np.nan if d["traffic_total"] is None else d["traffic_total"]],
                                 dtype=float)}
    if state.cv_index is not None:
        arrays["cv_index"] = np.asarray(state.cv_index, dtype=np.int64)
        arrays["cv_values"] = np.asarray(state.cv_values, dtype=float)
    return body, arrays


def state_from_payload(meta: dict, arrays: dict[str, np.ndarray]) -> BaselineState:
    m = meta
    design = {"level_mean": float(arrays["design"][0]) if m["has_level"] else None,
              "traffic_total": float(arrays["design"][1]) if m["has_traffic"] else None,
              "origin": pd.Timestamp(int(m["origin"]))}
    return BaselineState(
        m["code"], list(m["cols"]), {g: list(c) for g, c in m["groups"].items()},
        np.asarray(arrays["feat_mean"], dtype=float), np.asarray(arrays["feat_std"], dtype=float),
        np.asarray(arrays["coef"], dtype=float), float(m["intercept"]),
        pd.Timestamp(int(m["reference_end"])), pd.Timestamp(int(m["train_start"])),
        float(m["residual_sigma"]), float(m["residual_rho"]), float(m["r2_reference"]),
        design, n_reference=int(m["n_reference"]),
        cv_index=np.asarray(arrays["cv_index"], dtype=np.int64) if m["has_cv"] else None,
        cv_values=np.asarray(arrays["cv_values"], dtype=float) if m["has_cv"] else None,
        folds=int(m["folds"]), buffer_days=int(m["buffer_days"]))


def validate_state(state: BaselineState) -> None:
    """Raise ``store.InvalidState`` unless ``state`` is complete and consistent."""
    ms.need(isinstance(state, BaselineState), "not a BaselineState")
    p = len(ms.need_codes(state.cols, "cols"))
    ms.need(p > 0, "no feature columns")
    ms.need(isinstance(state.groups, dict) and all(
        isinstance(c, list) and set(c) <= set(state.cols) for c in state.groups.values()),
        "groups")
    for name in ("feat_mean", "feat_std", "coef"):
        ms.need_array(getattr(state, name), name, 1, "f", (p,), finite=True)
    for name in ("intercept", "residual_sigma", "residual_rho", "r2_reference"):
        ms.need_float(getattr(state, name), name)
    ms.need(state.residual_sigma >= 0, "residual_sigma < 0")
    ms.need(isinstance(state.reference_end, pd.Timestamp)
            and isinstance(state.train_start, pd.Timestamp), "timestamps")
    if state.cv_index is not None or state.cv_values is not None:
        idx = ms.need_array(state.cv_index, "cv_index", 1, "iu")
        ms.need_array(state.cv_values, "cv_values", 1, "f", (len(idx),))


def fingerprint_inputs(ad: AssetData, code: str) -> dict:
    return ms.fingerprint_inputs(ad, "baseline", code, SCHEMA_VERSION,
                                 {**HYPER, "cv_folds": CV_FOLDS,
                                  "cv_buffer_days": CV_BUFFER_DAYS})


def train_window(ad: AssetData, state: BaselineState) -> dict:
    """Training window of a baseline state: from the first reading of its inputs to the end
    of its reference period (CV residuals are inside it too)."""
    inputs = ms.default_inputs(ad, "baseline", state.code)
    return ms.make_train_window(ad, inputs, ms.first_reading(ad, inputs), state.reference_end,
                                state.n_reference)


def _metrics(state: BaselineState) -> dict:
    out = {"r2_reference": state.r2_reference, "residual_sigma": state.residual_sigma,
           "n_reference_days": float(state.n_reference)}
    if state.cv_values is not None and len(state.cv_values):
        out["cv_rmse"] = float(np.sqrt(np.mean(state.cv_values ** 2)))
    return out


def baseline_state(ad: AssetData, code: str, store=None) -> BaselineState:
    """Fitted state of ``code`` with CV residuals: loaded from ``store`` when it holds a valid
    one, else fitted (and put). Memoised on the accessor."""
    def build() -> BaselineState:
        state, _ = ms.load_or_fit(
            store, ad, "baseline", code, fingerprint_inputs(ad, code),
            fit=lambda: fit_state(ad, code, cv=True), to_payload=state_to_payload,
            from_payload=state_from_payload, window=lambda s: train_window(ad, s),
            metrics=_metrics, validate=validate_state)
        return state
    return ad.memo(("baseline_state", code, store is not None), build)


# =========================================================================== entry points
def fit_baseline(ad: AssetData, code: str, reference_days: int = REFERENCE_DAYS,
                 groups_used: tuple[str, ...] | None = None, store=None) -> BaselineFit:
    """Fit the baseline on the reference period and evaluate it over the whole record.

    ``store`` (or ``ad.model_store``): a ``store.ModelStoreProtocol``; the fitted state is
    loaded from it (or fitted and put) for the default reference and groups. Without a store
    the result is the in-memory fit."""
    store = ms.resolve(ad, store)
    if store is not None and reference_days == REFERENCE_DAYS and groups_used is None:
        return apply_state(ad, baseline_state(ad, code, store))
    return _fit(ad, code, reference_days, groups_used)[1]


CV_FOLDS = 6            # contiguous blocks of the reference period (~2 months each)
CV_BUFFER_DAYS = 15     # days either side of a held-out block left out of its training set


def cv_residuals(ad: AssetData, code: str, folds: int = CV_FOLDS,
                 buffer_days: int = CV_BUFFER_DAYS, store=None) -> pd.Series:
    """Out-of-sample residuals over the whole record.

    After the reference period the residual is already out-of-sample (the fit never saw those
    days). Inside it, the ordinary residual is in-sample: the ridge fit has absorbed part of the
    slow measurement wander, so it is 1.5-2x smaller (RMS) than what the model does on new data.
    Here each of ``folds`` contiguous blocks of the reference period is predicted by a fit on the
    rest of the period, leaving out ``buffer_days`` either side of the block (the residual is
    autocorrelated, so neighbouring days would leak). Used where reference residuals are compared
    with live ones (behaviour / MSPC reference). With a ``store`` (or ``ad.model_store``) the
    CV residuals come from the stored baseline state."""
    store = ms.resolve(ad, store)

    def build() -> pd.Series:
        if store is not None and folds == CV_FOLDS and buffer_days == CV_BUFFER_DAYS:
            return cv_from_state(ad, baseline_state(ad, code, store))
        frame, cols, _, reference_end, _ = _prepare(ad, code)
        expected, _, _ = _fit_predict(frame.loc[:reference_end], frame, cols)
        return _cv_fill(frame, cols, reference_end, frame["observed"] - expected, folds,
                        buffer_days)
    return ad.memo(("cv_residual", code, folds, buffer_days), build)
