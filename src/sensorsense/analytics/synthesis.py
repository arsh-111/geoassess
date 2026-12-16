"""Cross-feature synthesis: do lag, hysteresis and forecast tell a consistent story?

Each analysis answers its own question with its own uncertainty. When they describe the same
physics they must agree; when they do not, at least one of them is wrong (or the model behind it
is inadequate). Checks, each passed / failed / not applicable (``passed=None``):

    lag_vs_hysteresis_phase   the hysteresis phase lag (load peak -> response peak) agrees with
                              the accepted lag for the same driver within max(24 h, 50 %); both
                              are daily-resolution estimates of the same delay
    lag_confidence_vs_forecast when a lag is high-confidence, the driver-aware members (LightGBM,
                              HST baseline) must beat persistence at horizons >= that lag
    residual_whiteness        Ljung-Box (10 lags) on the HST baseline residual of the reference
                              period; passed when p > 0.01 or the long-run sigma inflation
                              sqrt((1 + rho) / (1 - rho)) < 3 (rho < 0.8): strong residual memory
                              = a missing or mis-lagged driver
    forecast_calibration      PIT roughly uniform (chi-square p > 0.01, or every PIT bin within
                              +-0.05 of 0.10) and coverage of the 90 % interval within +-5 %
    hysteresis_vs_model       a clearly hysteretic response (consensus hysteretic, |HI| >= 0.2)
                              while the baseline explains < 80 % of the reference variance =
                              model inadequacy
Overall confidence: high with no failed check, medium with one, low otherwise.
"""

from __future__ import annotations

import numpy as np
from scipy.stats import chi2

from .accessor import AssetData
from .conformal import forecast
from .health import try_baseline
from .hysteresis import analyze_hysteresis
from .lag import analyze_lag

PRIMARY_LOADS = ("water_level", "temperature", "excavation", "traffic", "rainfall")


def _check(check: str, title: str, passed: bool | None, detail: str) -> dict:
    return {"check": check, "title": title, "passed": passed, "detail": detail}


def ljung_box(r: np.ndarray, lags: int = 10) -> tuple[float, float]:
    r = r[np.isfinite(r)]
    n = len(r)
    if n <= lags + 2:
        return np.nan, np.nan
    rc = r - r.mean()
    den = float(rc @ rc) or 1.0
    acf = np.array([float(rc[:-k] @ rc[k:]) / den for k in range(1, lags + 1)])
    q = n * (n + 2) * float(np.sum(acf ** 2 / (n - np.arange(1, lags + 1))))
    return q, float(chi2.sf(q, lags))


def synthesize(ad: AssetData, code: str, store=None) -> dict:
    """schemas.AnalysisSynthesis for one response instrument (memoised).

    ``store`` (``store.ModelStoreProtocol``, default ``ad.model_store``): attached to the
    accessor when it has none, so the lag, forecast and baseline models are loaded from it."""
    if store is not None and getattr(ad, "model_store", None) is None:
        ad.model_store = store
    if ad.spec(code).role == "driver":
        raise ValueError(f"{code} measures a driver; synthesis applies to response instruments")
    return ad.memo(("synthesis", code), lambda: _synthesize(ad, code))


def _safe(fn, *args):
    try:
        return fn(*args)
    except ValueError:
        return None


def _synthesize(ad: AssetData, code: str) -> dict:
    drivers = ad.drivers_of(code) or [d for d in ad.drivers if d in PRIMARY_LOADS][:1]
    lags = {d: r for d in drivers if (r := _safe(analyze_lag, ad, code, d)) is not None}
    load = next((d for d in PRIMARY_LOADS if d in drivers), None)
    hyst = _safe(analyze_hysteresis, ad, code, load) if load else None
    fc = _safe(forecast, ad, code, 72)
    checks = []

    # ---- lag vs hysteresis phase
    cons = (hyst or {}).get("consensus") or {}
    phase = cons.get("phase_lag_hours")
    lag_same = lags.get(load) if load else None
    if lag_same and lag_same["accepted"] and phase is not None:
        lag_h = float(lag_same["lag_hours"])
        tol = max(24.0, 0.5 * lag_h)
        ok = abs(phase - lag_h) <= tol
        checks.append(_check("lag_vs_hysteresis_phase", f"Lag vs hysteresis phase ({load})", ok,
                             f"accepted lag {lag_h:.0f} h, hysteresis phase lag {phase:.0f} h "
                             f"(tolerance {tol:.0f} h)."))
    else:
        checks.append(_check("lag_vs_hysteresis_phase", "Lag vs hysteresis phase", None,
                             "needs an accepted lag and a hysteresis phase lag for the same "
                             "load."))

    # ---- lag confidence vs forecast skill
    high = [(d, r) for d, r in lags.items() if r.get("confidence") == "high"]
    mae = ((fc or {}).get("evaluation_detail") or {}).get("member_mae_by_horizon_hours")
    if high and mae:
        d, r = high[0]
        hs = [h for h in mae["persistence"] if float(h) >= float(r["lag_hours"])]
        if hs:
            wins = [h for h in hs
                    if min(mae["lightgbm"][h], mae["hst_baseline"][h]) < mae["persistence"][h]]
            ok = len(wins) >= 0.5 * len(hs)
            checks.append(_check("lag_confidence_vs_forecast", "Lag confidence vs forecast skill",
                                 ok, f"lag to {d} is high-confidence ({r['lag_hours']:.0f} h); "
                                     f"driver-aware members beat persistence at {len(wins)}/"
                                     f"{len(hs)} horizons >= the lag."))
        else:
            checks.append(_check("lag_confidence_vs_forecast", "Lag confidence vs forecast skill",
                                 None, f"lag to {d} ({r['lag_hours']:.0f} h) is longer than the "
                                       f"72 h forecast horizon."))
    else:
        checks.append(_check("lag_confidence_vs_forecast", "Lag confidence vs forecast skill",
                             None, "no high-confidence lag or no forecast evaluation."))

    # ---- residual whiteness
    fit = try_baseline(ad, code)
    if fit is not None:
        ref = fit.frame.loc[: fit.reference_end, "residual"].to_numpy()
        q, p = ljung_box(ref)
        rho = fit.residual_rho
        inflation = float(np.sqrt((1 + rho) / (1 - rho)))
        ok = bool((np.isfinite(p) and p > 0.01) or inflation < 3)
        checks.append(_check("residual_whiteness", "Baseline residual whiteness", ok,
                             f"Ljung-Box Q(10) = {q:.0f} (p = {p:.3g}); lag-1 autocorrelation "
                             f"{rho:.2f}, long-run sigma inflation x{inflation:.1f}"
                             + ("" if ok else " - a driver may be missing or mis-lagged") + "."))
    else:
        checks.append(_check("residual_whiteness", "Baseline residual whiteness", None,
                             "no baseline (too little data)."))

    # ---- forecast calibration
    ev = (fc or {}).get("evaluation")
    if ev:
        p_pit = (fc.get("evaluation_detail") or {}).get("pit_uniform_p")
        cov_ok = abs(ev["coverage"] - fc["coverage_target"]) <= 0.05
        # thousands of autocorrelated test rows make the chi-square p tiny for any visible
        # deviation, so a PIT histogram within +-0.05 of flat (0.10 per bin) also passes
        max_dev = max(abs(v - 0.1) for v in ev["pit_histogram"]) if ev["pit_histogram"] else 1
        pit_ok = (p_pit is not None and p_pit > 0.01) or max_dev <= 0.05
        checks.append(_check("forecast_calibration", "Forecast calibration", cov_ok and pit_ok,
                             f"held-out coverage {ev['coverage']:.2f} (target "
                             f"{fc['coverage_target']:.2f}); PIT uniformity p = "
                             f"{p_pit if p_pit is not None else float('nan'):.3g}, largest PIT "
                             f"bin deviation from flat {max_dev:.2f}."))
    else:
        checks.append(_check("forecast_calibration", "Forecast calibration", None,
                             "no forecast evaluation."))

    # ---- hysteresis vs model
    hi = ((hyst or {}).get("indices") or {}).get("lloyd_hi")
    if cons and fit is not None and hi is not None:
        strong = cons.get("hysteretic") is True and abs(hi) >= 0.2
        ok = not (strong and fit.r2_reference < 0.8)
        checks.append(_check("hysteresis_vs_model", "Hysteresis vs baseline model", ok,
                             f"hysteresis {'strong' if strong else 'weak or absent'} "
                             f"(HI {hi:+.2f}, {cons.get('direction')}); baseline R2 "
                             f"{fit.r2_reference:.2f}"
                             + (" - the baseline does not capture the loop" if not ok else "")
                             + "."))
    else:
        checks.append(_check("hysteresis_vs_model", "Hysteresis vs baseline model", None,
                             "needs hysteresis indices and a baseline."))

    failed = [c for c in checks if c["passed"] is False]
    passed = [c for c in checks if c["passed"] is True]
    confidence = "high" if not failed else "medium" if len(failed) == 1 else "low"
    summary = (f"{len(passed)} of {len(checks)} consistency checks passed, {len(failed)} "
               f"failed, {len(checks) - len(passed) - len(failed)} not applicable"
               + (": " + "; ".join(c["title"].lower() for c in failed) if failed else "")
               + f". Overall confidence {confidence}.")
    return {"code": code, "lag": lags, "hysteresis": hyst, "forecast": fc, "checks": checks,
            "confidence": confidence, "summary": summary}
