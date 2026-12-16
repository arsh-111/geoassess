"""OK / WATCH / ALERT status per instrument, based on the driver-corrected residual.

Raw readings swing with the loads (water level, weather, excavation, traffic), so status is
judged on what the loads *cannot* explain (the baseline residual), plus data quality and design
alert levels:

    ALERT    residual >= 5 sigma over the last 30 days, or a design alert level is exceeded
    WATCH    residual >= 3 sigma, a significant residual trend, or a data-quality issue
    OK       otherwise
    UNKNOWN  no readings, or too little data for a load-based baseline
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.stats import kendalltau

from . import adaptive
from .accessor import AssetData
from .baseline import BaselineFit, fit_baseline
from .quality import check_quality

RECENT_DAYS = 30
TREND_DAYS = 90
WATCH_SIGMAS = 3.0
ALERT_SIGMAS = 5.0


def exceeds(value: float, alert_level: float | None, normal: float | None = None) -> bool:
    """Whether ``value`` is beyond a design alert level.

    Alert levels sit outside the normal operating range, on the side of concern: an upper limit
    for most instruments, a lower limit for e.g. settlement or a groundwater drawdown limit.
    The side is taken from where normal readings (``normal``, the median of the early record)
    lie; without it a negative level is treated as a lower limit."""
    if alert_level is None:
        return False
    lower_limit = normal > alert_level if normal is not None else alert_level < 0
    return value <= alert_level if lower_limit else value >= alert_level


def normal_level(ad: AssetData, code: str) -> float | None:
    """Median of the first year of daily readings (the normal operating level)."""
    def build() -> float | None:
        s = ad.as_series(code, "D").dropna()
        if s.empty:
            return None
        return float(s.loc[: s.index[0] + pd.Timedelta(days=365)].median())
    return ad.memo(("normal_level", code), build)


def get_baseline(ad: AssetData, code: str, store=None) -> BaselineFit:
    """Baseline fit memoised on the accessor (treat the returned frame as read-only).
    ``store`` (default ``ad.model_store``): load / put the fitted state (``baseline``); the
    result is the same with or without it."""
    return ad.memo(("baseline", code), lambda: fit_baseline(ad, code, store=store))


def try_baseline(ad: AssetData, code: str, store=None) -> BaselineFit | None:
    try:
        return get_baseline(ad, code, store)
    except ValueError:
        return None


def residual_trend(fit: BaselineFit, days: int = TREND_DAYS) -> dict:
    r = fit.frame["residual"].tail(days)
    x = np.arange(len(r))
    tau, p = kendalltau(x, r.to_numpy())
    slope = float(np.polyfit(x, r.to_numpy(), 1)[0])
    change = slope * len(r)
    # Residuals are autocorrelated, which makes Kendall's p-value optimistic. Also require the
    # change to exceed twice the long-run std, sigma * sqrt((1 + rho) / (1 - rho)).
    rho = fit.residual_rho
    long_run_sigma = fit.residual_sigma * np.sqrt((1 + rho) / (1 - rho))
    p = float(p) if np.isfinite(p) else 1.0
    return {"days": len(r), "slope_per_day": round(slope, 4), "change": round(change, 3),
            "change_sigmas": round(change / fit.residual_sigma, 1),
            "kendall_tau": round(float(np.nan_to_num(tau)), 3), "p_value": p,
            "significant": bool(p < 0.01 and abs(change) > 2 * long_run_sigma)}


def adaptive_frame(ad: AssetData, code: str) -> pd.DataFrame | None:
    """Daily adaptive scale + CUSUM of a response instrument's residual (``analytics.adaptive``),
    or None without a baseline."""
    def build():
        fit = try_baseline(ad, code)
        if fit is None:
            return None
        resets = ad.memo(("regime_resets",),
                         lambda: adaptive.regime_resets(ad.driver_frame("D")))
        return adaptive.detect(fit.frame["residual"], fit.residual_sigma, fit.residual_rho,
                               start=fit.reference_end, resets=resets)
    return ad.memo(("adaptive", code), build)


def early_warning(ad: AssetData, code: str) -> dict | None:
    """Adaptive early-detection signal of one instrument: CUSUM state, regime-aware scale and
    the same-zone instruments also in alarm. Separate from (and never changes) ``status``."""
    frame = adaptive_frame(ad, code)
    fit = try_baseline(ad, code)
    if frame is None or fit is None:
        return None
    out = adaptive.summary(frame, fit.residual_sigma)
    zone = ad.spec(code).zone
    peers = {c: zone for c in ad.list_codes(include_drivers=False)
             if c != code and zone and ad.spec(c).zone == zone}
    alarms = {code: out["alarm"]}
    for c in peers:
        f = adaptive_frame(ad, c)
        alarms[c] = bool(f is not None and not f.empty and f["alarm"].iloc[-1])
    out["zone"] = zone or None
    out["zone_support"] = adaptive.zone_support(alarms, {**peers, code: zone})[code]
    return out


def assess(ad: AssetData, code: str) -> dict:
    return ad.memo(("health", code), lambda: _assess(ad, code))


def _assess(ad: AssetData, code: str) -> dict:
    sp = ad.spec(code)
    base = {"code": code, "sensor_id": code, "unit": sp.unit, "alert_level": sp.alert_level}
    if not ad.has_data(code):
        return {**base, "status": "UNKNOWN", "reasons": ["no readings yet"], "latest": None,
                "quality": {"issues": [], "flatline": None, "step": None, "spikes": [],
                            "gaps": [], "out_of_range": None}}
    quality = check_quality(ad, code)
    latest = float(ad.get_series(code)["value"].iloc[-1])
    reasons: list[str] = []
    if quality["issues"]:
        reasons.append("data quality: " + ", ".join(quality["issues"]))

    if sp.role == "driver":
        status = "WATCH" if quality["issues"] else "OK"
        return {**base, "status": status, "reasons": reasons, "latest": round(latest, 3),
                "quality": quality}

    fit = try_baseline(ad, code)
    if fit is None:
        status = "UNKNOWN"
        reasons.append("not enough data for a load-based baseline")
        if exceeds(latest, sp.alert_level, normal_level(ad, code)):
            status = "ALERT"
            reasons.append(f"latest reading {latest:.2f} {sp.unit} exceeds the design alert "
                           f"level {sp.alert_level} {sp.unit}")
        return {**base, "status": status, "reasons": reasons, "latest": round(latest, 3),
                "quality": quality}

    z = fit.residual_z()
    z_recent = float(z.tail(RECENT_DAYS).mean())
    trend = residual_trend(fit)

    status = "WATCH" if quality["issues"] else "OK"
    if abs(z_recent) >= WATCH_SIGMAS:
        status = "WATCH"
        reasons.append(f"reading departs from the load-based expectation by {z_recent:+.1f} "
                       f"sigma (30-day mean)")
    if trend["significant"]:
        status = "WATCH"
        reasons.append(f"unexplained trend of {trend['change']:+.2f} {sp.unit} over "
                       f"{trend['days']} days")
    if abs(z_recent) >= ALERT_SIGMAS:
        status = "ALERT"
    if exceeds(latest, sp.alert_level, normal_level(ad, code)):
        status = "ALERT"
        reasons.append(f"latest reading {latest:.2f} {sp.unit} exceeds the design alert level "
                       f"{sp.alert_level} {sp.unit}")
    return {**base, "status": status, "reasons": reasons, "latest": round(latest, 3),
            "residual_z_30d": round(z_recent, 2), "residual_sigma": round(fit.residual_sigma, 4),
            "baseline_r2": fit.r2_reference, "baseline_terms": list(fit.groups),
            "alert_exceeded": exceeds(latest, sp.alert_level, normal_level(ad, code)),
            "residual_trend": trend, "quality": quality,
            "early_warning": early_warning(ad, code)}
