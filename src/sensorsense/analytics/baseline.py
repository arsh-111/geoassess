"""Driver-corrected baseline: what each instrument *should* read given the loads.

This is an HST-style model (Hydrostatic + Seasonal + Time), the standard statistical model in
dam surveillance, extended with antecedent rainfall:

    expected = hydrostatic(reservoir, smoothed at several time scales)
             + rainfall(antecedent rainfall indices)
             + seasonal(annual harmonics, standing in for thermal effects)
             + time(linear trend: normal creep / consolidation)

It is fitted on a *reference period* (the first year by default) when behaviour is assumed
normal. Afterwards the residual (observed - expected) is what the instrument does that the
loads cannot explain, which is what health checks, changepoints and RCA look at. Several
smoothing time constants stand in for unknown lags, so the model needs no lag estimate as
input.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .. import data

FILTER_DAYS = (1, 3, 7, 15, 30)   # exponential smoothing time constants
REFERENCE_DAYS = 365
GROUPS = ("hydrostatic", "rainfall", "seasonal", "time")
CREEPING_KINDS = {"inclinometer", "gnss"}   # instruments with a real time-dependent term
# Seasonal (thermal) term: joints open and close with temperature and soil dries in summer.
# Embankment displacement is not thermally driven (that matters for concrete dams), and a
# seasonal term next to a time term over one reference year makes the two confounded.
THERMAL_KINDS = {"joint_meter", "soil_moisture"}


def load_groups_for(sensor_id: str) -> tuple[str, ...]:
    """Which HST terms apply to an instrument, from its physics.

    A time term on an instrument that does not creep is harmful: with one reference year it
    is confounded with the annual cycle and extrapolates into a false trend.
    """
    sp = data.spec(sensor_id)
    groups = []
    if sp.reservoir is not None or sp.kind in CREEPING_KINDS:
        groups.append("hydrostatic")
    if sp.rainfall is not None:
        groups.append("rainfall")
    if sp.temperature is not None or sp.kind in THERMAL_KINDS:
        groups.append("seasonal")
    if sp.kind in CREEPING_KINDS:
        groups.append("time")
    return tuple(groups) or GROUPS


def _ewm(series: pd.Series, days: float) -> pd.Series:
    return series.ewm(alpha=1 - np.exp(-1 / days), adjust=False).mean()


def design_matrix(drivers: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, list[str]]]:
    """Daily features from the driver frame (columns rainfall, reservoir, temperature)."""
    feats: dict[str, pd.Series] = {}
    groups: dict[str, list[str]] = {g: [] for g in GROUPS}

    level = drivers["reservoir"] - drivers["reservoir"].mean()
    for d in FILTER_DAYS:
        smoothed = _ewm(level, d)
        feats[f"h_ewm{d}"] = smoothed
        groups["hydrostatic"].append(f"h_ewm{d}")
    feats["h_sq"] = _ewm(level, 3) ** 2          # mild non-linearity of the hydrostatic load
    groups["hydrostatic"].append("h_sq")

    for d in FILTER_DAYS:
        feats[f"rain_ewm{d}"] = _ewm(drivers["rainfall"], d)
        groups["rainfall"].append(f"rain_ewm{d}")

    doy = 2 * np.pi * drivers.index.day_of_year.to_numpy() / 365.25
    for k in (1, 2):
        feats[f"sin{k}"] = pd.Series(np.sin(k * doy), drivers.index)
        feats[f"cos{k}"] = pd.Series(np.cos(k * doy), drivers.index)
        groups["seasonal"] += [f"sin{k}", f"cos{k}"]

    feats["t_years"] = pd.Series((drivers.index - drivers.index[0]) / pd.Timedelta(days=365.25),
                                 drivers.index)
    groups["time"].append("t_years")
    return pd.DataFrame(feats), groups


def ridge_fit(X: np.ndarray, y: np.ndarray, alpha: float = 1.0) -> tuple[np.ndarray, float]:
    """Ridge regression on standardised features (intercept not penalised)."""
    y_mean = y.mean()
    A = X.T @ X + alpha * np.eye(X.shape[1])
    coef = np.linalg.solve(A, X.T @ (y - y_mean))
    return coef, float(y_mean - X.mean(axis=0) @ coef)


@dataclass
class BaselineFit:
    sensor_id: str
    frame: pd.DataFrame             # observed, expected, residual, contribution_<group>
    reference_end: pd.Timestamp
    residual_sigma: float           # robust std of the residual over the reference period
    residual_rho: float             # lag-1 autocorrelation of the reference residual
    r2_reference: float

    def residual_z(self) -> pd.Series:
        return self.frame["residual"] / self.residual_sigma


def fit_baseline(sensor_id: str, reference_days: int = REFERENCE_DAYS,
                 groups_used: tuple[str, ...] | None = None) -> BaselineFit:
    """Fit the baseline on the reference period and evaluate it over the whole record."""
    if data.spec(sensor_id).role == "driver":
        raise ValueError(f"{sensor_id} is a driver, not a response instrument")
    drivers = data.driver_frame("D")
    observed = data.as_series(sensor_id, "D")
    X, groups = design_matrix(drivers)
    groups_used = groups_used or load_groups_for(sensor_id)
    if groups_used:
        keep = [c for g in groups_used for c in groups[g]]
        X, groups = X[keep], {g: groups[g] for g in groups_used}

    frame = X.join(observed.rename("observed"), how="inner").dropna()
    reference_end = frame.index[0] + pd.Timedelta(days=reference_days)
    ref = frame.loc[:reference_end]
    cols = list(X.columns)

    mean, std = ref[cols].mean(), ref[cols].std().replace(0, 1.0)
    coef_arr, intercept = ridge_fit(((ref[cols] - mean) / std).to_numpy(),
                                    ref["observed"].to_numpy())

    Z = (frame[cols] - mean) / std
    coef = pd.Series(coef_arr, index=cols)
    out = pd.DataFrame(index=frame.index)
    out["observed"] = frame["observed"]
    out["expected"] = Z @ coef + intercept
    out["residual"] = out["observed"] - out["expected"]
    for g, members in groups.items():  # additive contribution of each load group
        out[f"contribution_{g}"] = Z[members] @ coef[members]

    ref_resid = out.loc[:reference_end, "residual"]
    sigma = float(1.4826 * np.median(np.abs(ref_resid - ref_resid.median())))
    rho = float(np.clip(ref_resid.autocorr(1), 0.0, 0.99))
    ss_tot = float(((ref["observed"] - ref["observed"].mean()) ** 2).sum())
    r2 = 1 - float((ref_resid ** 2).sum()) / ss_tot if ss_tot else 0.0
    return BaselineFit(sensor_id, out, reference_end, max(sigma, 1e-6), round(rho, 3),
                       round(r2, 3))
