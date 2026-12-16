"""Time-of-failure prediction by inverse velocity (Fukuzono 1985). Pure functions, no I/O.

For accelerating creep toward failure the inverse of the velocity falls roughly linearly in time
and reaches zero at failure. At each reading:

    velocity        |least-squares slope| of the readings over ``smooth_days`` (units/day)
    inverse vel.    1 / velocity (day/unit); undefined where the velocity is ~0
    fit             least-squares line of inverse velocity over the last ``window_days``
    prediction      where the line reaches zero, if it falls (slope < 0), fits (R2 >= 0.5,
                    >= 5 points spanning half the window) and is still above zero now

Limits, reported with every result rather than hidden: the prediction depends on the fit window
(so several windows are shown side by side), assumes the acceleration continues the same way,
and in back-analyses of real slope failures it often predicts late, sometimes only after the
collapse. It supports a TARP decision; it is never a guarantee.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .tarp import NS_PER_DAY, rolling_slope

TOF_VERSION = "0.8.0"
DEFAULT_WINDOWS = (7.0, 14.0, 30.0)
MIN_R2 = 0.5
MIN_POINTS = 5
MIN_SPAN = 0.5                # fraction of the window the fitted points must span
VELOCITY_EPS = 1e-9
SERIES_POINTS = 400           # inverse-velocity points returned for charting

CAVEATS = (
    "The prediction depends on the fit window: compare the windows, do not pick the "
    "convenient one.",
    "Inverse velocity assumes the movement keeps accelerating the same way; in back-analyses "
    "of real failures it often predicts late, sometimes only after the collapse.",
    "Velocity is the magnitude of the smoothed rate: noise, reversals and slow movement make "
    "the inverse velocity unreliable.",
    "Use it to support a TARP decision, never as a guarantee of the failure time.",
)


def smoothing_days(window_days: float) -> float:
    """Velocity smoothing for a fit window: a third of it, at least one day (hourly survey
    noise of ~1 mm swamps a ~1 mm/day velocity over shorter spans)."""
    return max(1.0, float(window_days) / 3.0)


def inverse_velocity(t_ns: np.ndarray, v: np.ndarray, smooth_days: float) -> np.ndarray:
    vel = np.abs(rolling_slope(t_ns, v, smooth_days))
    with np.errstate(divide="ignore", invalid="ignore"):
        iv = 1.0 / vel
    iv[~(vel > VELOCITY_EPS)] = np.nan
    return iv


def rolling_fit(t_ns: np.ndarray, y: np.ndarray, window_days: float,
                lag_days: float = 0.0) -> dict[str, np.ndarray]:
    """Least-squares line of the finite ``y`` over the readings in ``[t - window, t]`` at each
    reading: ``slope`` (per day), ``fit`` (the line at t), ``r2`` and ``n`` (points used). Each
    point sits at its time minus ``lag_days`` (a trailing slope measures the velocity half its
    window earlier). NaN with fewer than MIN_POINTS finite points or a span < MIN_SPAN."""
    n = len(y)
    nan = np.full(n, np.nan)
    if n == 0:
        return {"slope": nan, "fit": nan, "r2": nan, "n": np.zeros(0, dtype=int)}
    x = (t_ns - t_ns[0]) / NS_PER_DAY
    w = float(window_days)
    ok = np.isfinite(y)
    m = ok.astype(float)
    xc = x - x.mean()                                   # centred: well-conditioned sums
    xp = xc - float(lag_days)                           # where each point's value applies
    gm = float(np.nanmean(y)) if ok.any() else 0.0
    yc = np.where(ok, y - gm, 0.0)

    def cum(a: np.ndarray) -> np.ndarray:
        return np.concatenate([[0.0], np.cumsum(a)])

    cn, cx, cy = cum(m), cum(m * xp), cum(yc)
    cxx, cxy, cyy = cum(m * xp * xp), cum(m * xp * yc), cum(yc * yc)
    cfirst = np.concatenate([[np.inf], np.where(ok, x, np.inf)])
    start = np.searchsorted(x, x - w - 1e-9, side="left")
    idx = np.arange(n)

    def win(c: np.ndarray) -> np.ndarray:
        return c[idx + 1] - c[start]

    cnt = win(cn)
    with np.errstate(divide="ignore", invalid="ignore"):
        sx, sy = win(cx), win(cy)
        sxx = win(cxx) - sx * sx / cnt
        sxy = win(cxy) - sx * sy / cnt
        syy = win(cyy) - sy * sy / cnt
        slope = sxy / sxx
        fit = gm + sy / cnt + slope * (xc - sx / cnt)
        r2 = sxy * sxy / (sxx * syy)
    # span of the finite points in each window: first finite x at/after start .. last one
    first_ok = np.minimum.accumulate(cfirst[::-1])[::-1][start + 1]
    last_ok = pd.Series(np.where(ok, x, np.nan)).ffill().to_numpy()
    span = last_ok - first_ok
    good = (cnt >= MIN_POINTS) & (span >= MIN_SPAN * w) & (sxx > 1e-12) & (syy > 0)
    return {"slope": np.where(good, slope, np.nan), "fit": np.where(good, fit, np.nan),
            "r2": np.where(good, r2, np.nan), "n": cnt.astype(int)}


def rolling_tof(t_ns: np.ndarray, v: np.ndarray, window_days: float,
                smooth_days: float | None = None) -> np.ndarray:
    """Predicted days to failure at each reading (NaN where there is no valid prediction)."""
    sd = smoothing_days(window_days) if smooth_days is None else float(smooth_days)
    f = rolling_fit(t_ns, inverse_velocity(t_ns, v, sd), window_days, sd / 2)
    with np.errstate(invalid="ignore", divide="ignore"):
        days = -f["fit"] / f["slope"]
        valid = (f["slope"] < 0) & (f["fit"] > 0) & (f["r2"] >= MIN_R2)
    return np.where(valid, days, np.nan)


def analyse(values: pd.Series, windows=DEFAULT_WINDOWS, at=None) -> dict:
    """Time-of-failure prediction for one instrument as of ``at`` (default: the last reading;
    a past ``at`` gives the hindcast an engineer would have had then).

    Returns ``{"as_of", "windows": [...], "spread_days", "series": [{t, inverse_velocity}],
    "caveats": [...]}``; each window has status ``accelerating`` / ``not_accelerating`` /
    ``insufficient_data``, the predicted time, days to failure, R2, points and the fitted line's
    end points (for drawing)."""
    s = values.dropna().sort_index()
    s = s[~s.index.duplicated(keep="last")]
    if at is not None:
        at = pd.Timestamp(at)
        if s.index.tz is None and at.tz is not None:
            at = at.tz_convert(None)
        elif s.index.tz is not None and at.tz is None:
            at = at.tz_localize(s.index.tz)
        s = s[s.index <= at]
    if s.empty:
        return {"as_of": None, "windows": [{"window_days": float(w), "status": "insufficient_data"}
                                           for w in windows],
                "spread_days": None, "series": [], "caveats": list(CAVEATS)}
    t_ns = s.index.as_unit("ns").asi8.astype(float)
    v = s.to_numpy(dtype=float)
    now = s.index[-1]
    out = []
    for w in windows:
        w = float(w)
        sd = smoothing_days(w)
        iv = inverse_velocity(t_ns, v, sd)
        f = rolling_fit(t_ns, iv, w, sd / 2)
        slope, fit, r2, n = f["slope"][-1], f["fit"][-1], f["r2"][-1], int(f["n"][-1])
        row: dict = {"window_days": w, "smoothing_days": sd, "n_points": n,
                     "r2": None if not np.isfinite(r2) else round(float(r2), 4),
                     "slope": None if not np.isfinite(slope) else float(slope)}
        if not np.isfinite(slope):
            row["status"] = "insufficient_data"
        elif slope < 0 and fit > 0 and r2 >= MIN_R2:
            days = float(-fit / slope)
            row.update(status="accelerating", days_to_failure=round(days, 3),
                       predicted_failure=(now + pd.Timedelta(days=days)).isoformat())
        else:
            row["status"] = "not_accelerating"
        if np.isfinite(slope):
            row["fit_line"] = [{"t": (now - pd.Timedelta(days=w)).isoformat(),
                                "inverse_velocity": float(fit - slope * w)},
                               {"t": now.isoformat(), "inverse_velocity": float(fit)}]
        out.append(row)
    days = [r["days_to_failure"] for r in out if r.get("days_to_failure") is not None]
    longest = max(float(w) for w in windows)
    sd_min = smoothing_days(min(float(w) for w in windows))
    iv = inverse_velocity(t_ns, v, sd_min)
    keep = (t_ns >= t_ns[-1] - longest * NS_PER_DAY) & np.isfinite(iv)
    pts = np.flatnonzero(keep)
    if len(pts) > SERIES_POINTS:
        pts = pts[np.linspace(0, len(pts) - 1, SERIES_POINTS).astype(int)]
    caveats = list(CAVEATS)
    spread = round(max(days) - min(days), 3) if len(days) > 1 else None
    if spread is not None and spread > 0.5 * float(np.median(days)):
        caveats.insert(0, f"The windows disagree by {spread:.1f} days: treat any single "
                          "prediction with care.")
    return {"as_of": now.isoformat(), "windows": out, "spread_days": spread,
            "series": [{"t": (s.index[i] - pd.Timedelta(days=sd_min / 2)).isoformat(),
                        "inverse_velocity": float(iv[i])}
                       for i in pts],
            "caveats": caveats}
