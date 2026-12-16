"""What-if driver scenarios on an instrument's baseline (v0.7 digital twin). Pure, no I/O.

The baseline (``baseline.py``) predicts what an instrument should read from its drivers. A
scenario changes one or more drivers over a window (offset, scale or set, optionally ramped in
linearly) and the same fitted model, with the same design constants, predicts the response:

    response(t) = expected(drivers'(t)) + anchor

``anchor`` is the mean residual of the 30 days before the window (the part of the reading the
loads do not explain is carried forward unchanged). ``baseline`` is the same prediction with the
drivers unchanged; past the end of the record the unchanged drivers are held at their last value,
rainfall at its record mean.

Interval: split conformal per horizon h on the out-of-sample (cross-validated) reference
residuals: score = |r(t + h) - mean(r[t-30, t))|, the 90 % quantile with the finite-sample
correction. Empirical, not guaranteed on time series, and it does not cover drivers pushed
outside the range the model was fitted on (a caveat is added then).
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from . import baseline as bl
from .accessor import AssetData

ANCHOR_DAYS = 30
COVERAGE = 0.9
MODES = ("offset", "scale", "set")


def _apply(series: pd.Series, mode: str, value: float, ramp: bool) -> pd.Series:
    w = np.linspace(1.0 / len(series), 1.0, len(series)) if ramp else np.ones(len(series))
    if mode == "offset":
        return series + w * value
    if mode == "scale":
        return series * (1.0 + w * (value - 1.0))
    return series * (1.0 - w) + w * value                  # set (ramped from the current value)


def _conformal_half_widths(resid: pd.Series, days: int, coverage: float) -> np.ndarray:
    r = resid.dropna()
    anchor = r.rolling(ANCHOR_DAYS, min_periods=ANCHOR_DAYS // 2).mean().shift(1)
    out = np.full(days, np.nan)
    for h in range(days):
        scores = (r.shift(-h) - anchor).abs().dropna().to_numpy()
        if len(scores) < 30:
            break
        q = min(1.0, math.ceil((len(scores) + 1) * coverage) / len(scores))
        out[h] = float(np.quantile(scores, q))
    good = out[np.isfinite(out)]
    fill = good[-1] if len(good) else float(r.std() * 1.645)
    out[~np.isfinite(out)] = fill
    return np.maximum.accumulate(out)          # never narrower further ahead


def simulate(ad: AssetData, code: str, adjustments: list[dict], days: int = 30,
             start: pd.Timestamp | None = None, plan: dict | None = None,
             tarp_eval=None, coverage: float = COVERAGE) -> dict:
    """Predicted response of ``code`` under adjusted drivers.

    ``adjustments``: ``[{driver, mode: offset|scale|set, value, ramp}]``. ``start`` None = the day
    after the last reading (a forecast); else a past window over the recorded drivers.
    ``plan`` + ``tarp_eval`` (``analytics.tarp.evaluate_tarp``): TARP level of every scenario day
    (the 60 days of readings before the window are prepended so rate triggers have history).
    Raises ValueError for an unknown driver / mode or an instrument without a baseline."""
    sp = ad.spec(code)
    state = bl.baseline_state(ad, code)          # ValueError: driver or not enough data
    drivers = ad.driver_frame("D")
    names = [] if drivers.empty else list(drivers.columns)
    for a in adjustments:
        if a["driver"] not in names:
            raise ValueError(f"asset has no {a['driver']} driver (has: {', '.join(names)})")
        if a["mode"] not in MODES:
            raise ValueError(f"mode must be one of {', '.join(MODES)}")
    observed = ad.as_series(code, "D").dropna()
    last = observed.index[-1]
    t0 = (last + pd.Timedelta(days=1)) if start is None else pd.Timestamp(start).floor("D")
    if t0.tzinfo is None and last.tzinfo is not None:
        t0 = t0.tz_localize(last.tzinfo)
    elif t0.tzinfo is not None and last.tzinfo is None:
        t0 = t0.tz_convert("UTC").tz_localize(None)
    if t0 <= observed.index[0] + pd.Timedelta(days=ANCHOR_DAYS):
        raise ValueError("the window must start at least 30 days after the first reading")
    window = pd.date_range(t0, periods=days, freq="D")
    full = drivers.index.union(window)
    base = drivers.reindex(full)
    future = base.index > drivers.index[-1]
    if future.any():
        base = base.ffill()
        if "rainfall" in base:
            base.loc[future, "rainfall"] = float(drivers["rainfall"].mean())
    scen = base.copy()
    caveats: list[str] = []
    for a in adjustments:
        d = a["driver"]
        scen.loc[window, d] = _apply(base.loc[window, d], a["mode"], float(a["value"]),
                                     bool(a.get("ramp", False))).to_numpy()
        lo, hi = drivers[d].min(), drivers[d].max()
        if (scen.loc[window, d] > hi).any() or (scen.loc[window, d] < lo).any():
            caveats.append(f"{d} goes outside its recorded range ({lo:.4g} to {hi:.4g}): "
                           "the model extrapolates and the interval understates the uncertainty")
    used = {bl.GROUP_DRIVER[g] for g in state.groups if g in bl.GROUP_DRIVER}
    for d in sorted({a["driver"] for a in adjustments} - used):
        caveats.append(f"{code}'s baseline has no {d} term, so changing {d} has no modelled "
                       "effect" + (" (temperature enters only through seasonal harmonics)"
                                   if d == "temperature" else ""))

    def predict(drv: pd.DataFrame) -> pd.Series:
        X, _, _ = bl._design(drv, full, state.design)
        mean = pd.Series(state.feat_mean, index=state.cols)
        std = pd.Series(state.feat_std, index=state.cols)
        return bl._predict(X[state.cols], state.cols, mean, std, state.coef, state.intercept)[0]

    exp_base, exp_scen = predict(base), predict(scen)
    before = observed[(observed.index < t0)
                      & (observed.index >= t0 - pd.Timedelta(days=ANCHOR_DAYS))]
    anchor = float((before - exp_base.reindex(before.index)).mean()) if len(before) else 0.0
    if not np.isfinite(anchor):
        anchor = 0.0
    try:
        resid = bl.cv_from_state(ad, state).loc[:state.reference_end]
    except ValueError:
        resid = (observed - exp_base.reindex(observed.index)).loc[:state.reference_end]
    half = _conformal_half_widths(resid, days, coverage)
    b = exp_base.loc[window].to_numpy() + anchor
    s = exp_scen.loc[window].to_numpy() + anchor

    levels: list[str | None] = [None] * days
    peak = None
    if plan and tarp_eval is not None:
        hist = observed[observed.index >= t0 - pd.Timedelta(days=60)]
        hist = hist[hist.index < t0]
        series = pd.concat([hist, pd.Series(s, window)])
        r = tarp_eval(plan, series, unit=sp.unit, sensor_code=code)
        tl = r["timeline"].reindex(window)
        levels = [None if not isinstance(v, str) else v for v in tl["level"]]
        ranks = tl["rank"].dropna()
        if len(ranks):
            peak = tl["level"].loc[ranks.idxmax()]
    from .health import exceeds, normal_level

    exceed = any(exceeds(float(v), sp.alert_level, normal_level(ad, code)) for v in s)
    return {
        "code": code, "unit": sp.unit, "start": window[0], "days": days,
        "points": [{"timestamp": t, "baseline": round(float(bv), 6),
                    "scenario": round(float(sv), 6), "lower": round(float(sv - h), 6),
                    "upper": round(float(sv + h), 6), "tarp_level": lv}
                   for t, bv, sv, h, lv in zip(window, b, s, half, levels, strict=True)],
        "drivers": [{"driver": d, "baseline": [round(float(v), 6) for v in base.loc[window, d]],
                     "scenario": [round(float(v), 6) for v in scen.loc[window, d]]}
                    for d in sorted({a["driver"] for a in adjustments})],
        "coverage": coverage, "anchor": round(anchor, 6),
        "method": "baseline (HST ridge) re-evaluated on the adjusted drivers + 30-day residual "
                  "anchor; split-conformal interval per horizon on cross-validated reference "
                  "residuals",
        "peak_tarp_level": peak, "alert_level": sp.alert_level,
        "exceeds_alert_level": bool(exceed), "caveats": caveats}
