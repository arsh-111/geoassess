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
from dataclasses import dataclass

import numpy as np
import pandas as pd

from .accessor import AssetData

FILTER_DAYS = (1, 3, 7, 15, 30)   # exponential smoothing time constants
REFERENCE_DAYS = 365
MIN_DAYS = 60                     # fewer daily observations -> no baseline
GROUPS = ("hydrostatic", "rainfall", "seasonal", "time", "excavation", "traffic")
GROUP_DRIVER = {"hydrostatic": "water_level", "rainfall": "rainfall",
                "excavation": "excavation", "traffic": "traffic"}
# instruments with a real time-dependent term (creep, consolidation)
CREEPING_KINDS = {"inclinometer", "gnss", "prism", "extensometer", "settlement_point",
                  "convergence"}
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


def design_matrix(drivers: pd.DataFrame,
                  index: pd.DatetimeIndex | None = None
                  ) -> tuple[pd.DataFrame, dict[str, list[str]]]:
    """Daily features from the driver frame (columns = driver names present on the asset)."""
    if index is None:
        index = drivers.index
    drivers = drivers.reindex(index).interpolate(limit_direction="both")
    feats: dict[str, pd.Series] = {}
    groups: dict[str, list[str]] = {g: [] for g in GROUPS}

    if "water_level" in drivers:
        level = drivers["water_level"] - drivers["water_level"].mean()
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

    feats["t_years"] = pd.Series((index - index[0]) / pd.Timedelta(days=365.25), index)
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
        feats["tr_cum"] = tr.cumsum() / (tr.sum() or 1.0)
        groups["traffic"].append("tr_cum")
    return pd.DataFrame(feats), {g: m for g, m in groups.items() if m}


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


def _prepare(ad: AssetData, code: str, reference_days: int = REFERENCE_DAYS,
             groups_used: tuple[str, ...] | None = None
             ) -> tuple[pd.DataFrame, list[str], dict[str, list[str]], pd.Timestamp]:
    """Daily design frame (features + ``observed``), feature columns, groups used and the end
    of the reference period of one instrument."""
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
    X, groups = ad.memo(key, lambda: design_matrix(
        drivers if not drivers.empty else pd.DataFrame(index=index), index))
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
    return frame, list(X.columns), groups, reference_end


def _fit_predict(train: pd.DataFrame, test: pd.DataFrame, cols: list[str]
                 ) -> tuple[pd.Series, pd.DataFrame, pd.Series]:
    """Ridge fit on ``train`` (standardised with train statistics), prediction on ``test``.
    Returns the prediction, the standardised test features and the coefficients."""
    mean, std = train[cols].mean(), train[cols].std().replace(0, 1.0).fillna(1.0)
    coef_arr, intercept = ridge_fit(((train[cols] - mean) / std).to_numpy(),
                                    train["observed"].to_numpy())
    Z = (test[cols] - mean) / std
    coef = pd.Series(coef_arr, index=cols)
    return Z @ coef + intercept, Z, coef


def fit_baseline(ad: AssetData, code: str, reference_days: int = REFERENCE_DAYS,
                 groups_used: tuple[str, ...] | None = None) -> BaselineFit:
    """Fit the baseline on the reference period and evaluate it over the whole record."""
    frame, cols, groups, reference_end = _prepare(ad, code, reference_days, groups_used)
    ref = frame.loc[:reference_end]
    expected, Z, coef = _fit_predict(ref, frame, cols)
    out = pd.DataFrame(index=frame.index)
    out["observed"] = frame["observed"]
    out["expected"] = expected
    out["residual"] = out["observed"] - out["expected"]
    for g, members in groups.items():  # additive contribution of each load group
        out[f"contribution_{g}"] = Z[members] @ coef[members]

    ref_resid = out.loc[:reference_end, "residual"]
    sigma = float(1.4826 * np.median(np.abs(ref_resid - ref_resid.median())))
    rho = float(np.clip(np.nan_to_num(ref_resid.autocorr(1)), 0.0, 0.99))
    ss_tot = float(((ref["observed"] - ref["observed"].mean()) ** 2).sum())
    r2 = 1 - float((ref_resid ** 2).sum()) / ss_tot if ss_tot else 0.0
    return BaselineFit(code, out, reference_end, max(sigma, 1e-6), round(rho, 3),
                       round(r2, 3), tuple(groups))


CV_FOLDS = 6            # contiguous blocks of the reference period (~2 months each)
CV_BUFFER_DAYS = 15     # days either side of a held-out block left out of its training set


def cv_residuals(ad: AssetData, code: str, folds: int = CV_FOLDS,
                 buffer_days: int = CV_BUFFER_DAYS) -> pd.Series:
    """Out-of-sample residuals over the whole record.

    After the reference period the residual is already out-of-sample (the fit never saw those
    days). Inside it, the ordinary residual is in-sample: the ridge fit has absorbed part of the
    slow measurement wander, so it is 1.5-2x smaller (RMS) than what the model does on new data.
    Here each of ``folds`` contiguous blocks of the reference period is predicted by a fit on the
    rest of the period, leaving out ``buffer_days`` either side of the block (the residual is
    autocorrelated, so neighbouring days would leak). Used where reference residuals are compared
    with live ones (behaviour / MSPC reference)."""
    def build() -> pd.Series:
        frame, cols, _, reference_end = _prepare(ad, code)
        expected, _, _ = _fit_predict(frame.loc[:reference_end], frame, cols)
        resid = frame["observed"] - expected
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
    return ad.memo(("cv_residual", code, folds, buffer_days), build)
