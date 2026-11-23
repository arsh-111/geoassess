"""OK / WATCH / ALERT status per instrument, based on the driver-corrected residual.

Raw readings swing with the reservoir and the weather, so status is judged on what the loads
*cannot* explain (the baseline residual), plus data quality and design alert levels:

    ALERT  residual >= 5 sigma over the last 30 days, or a design alert level is exceeded
    WATCH  residual >= 3 sigma, a significant residual trend, or a data-quality issue
    OK     otherwise
"""

from __future__ import annotations

from functools import lru_cache

import numpy as np
from scipy.stats import kendalltau

from .. import data
from .baseline import BaselineFit, fit_baseline
from .quality import check_quality

RECENT_DAYS = 30
TREND_DAYS = 90
WATCH_SIGMAS = 3.0
ALERT_SIGMAS = 5.0


@lru_cache(maxsize=64)
def get_baseline(sensor_id: str) -> BaselineFit:
    """Cached baseline fit (treat the returned frame as read-only)."""
    return fit_baseline(sensor_id)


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
    return {"days": len(r), "slope_per_day": round(slope, 4), "change": round(change, 3),
            "change_sigmas": round(change / fit.residual_sigma, 1), "kendall_tau": round(tau, 3),
            "p_value": float(p),
            "significant": bool(p < 0.01 and abs(change) > 2 * long_run_sigma)}


def assess(sensor_id: str) -> dict:
    sp = data.spec(sensor_id)
    quality = check_quality(sensor_id)
    reasons: list[str] = []
    if quality["issues"]:
        reasons.append("data quality: " + ", ".join(quality["issues"]))

    if sp.role == "driver":
        status = "WATCH" if quality["issues"] else "OK"
        return {"sensor_id": sensor_id, "status": status, "reasons": reasons,
                "quality": quality}

    fit = get_baseline(sensor_id)
    z = fit.residual_z()
    z_recent = float(z.tail(RECENT_DAYS).mean())
    trend = residual_trend(fit)
    latest = float(data.get_series(sensor_id)["value"].iloc[-1])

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
    if sp.alert_level is not None and latest >= sp.alert_level:
        status = "ALERT"
        reasons.append(f"latest reading {latest:.2f} {sp.unit} exceeds the design alert level "
                       f"{sp.alert_level} {sp.unit}")
    return {"sensor_id": sensor_id, "status": status, "reasons": reasons,
            "latest": round(latest, 3), "unit": sp.unit, "alert_level": sp.alert_level,
            "residual_z_30d": round(z_recent, 2), "residual_sigma": round(fit.residual_sigma, 4),
            "baseline_r2": fit.r2_reference, "residual_trend": trend, "quality": quality}
