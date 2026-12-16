"""Adaptive early detection on the driver-corrected residual (v0.7), a separate signal.

The health check judges the 30-day mean residual against a sigma estimated once, in sample, on the
reference year. Two consequences: a small persistent shift needs weeks to move a 30-day mean past
3 sigma, and a reference year with another noise regime (e.g. during excavation) sets the scale
for ever. This module adds, without changing the health status:

- a regime-aware scale: robust (MAD) sigma of the residual over a trailing window that ends a
  guard band before the day judged (out of sample, so a developing shift cannot inflate its own
  scale), restarted at driver regime changes such as the end of excavation;
- a two-sided CUSUM (Page, 1954) on the residual standardised by that scale and by the
  autocorrelation inflation sqrt((1 + rho) / (1 - rho)); after a regime reset the in-control
  mean is re-estimated from the first ``MIN_DAYS`` of the new regime;
- zone support: the other instruments of the same zone that are in alarm at the same time.

The seasonal / environmental awareness comes from the baseline itself (the residual already has
the driver response removed). Pure: no I/O.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

WINDOW_DAYS = 180       # trailing window of the scale
GUARD_DAYS = 30         # the window ends this long before the day judged
MIN_DAYS = 60           # fewer residuals in the window -> reference sigma
K = 0.5                 # CUSUM allowance (detects shifts of ~1 long-run sigma)
H = 24.0                # CUSUM decision interval, chosen on development seed 7 only
                        # (eval/adaptive_report.md, ``validation_adaptive``)
SCALE_FLOOR = 0.5       # the scale never drops below this share of the reference sigma


def regime_resets(drivers: pd.DataFrame, days: int = 30) -> list[pd.Timestamp]:
    """Days a driver regime ends: excavation stops advancing after it advanced (the advance
    over ``days`` drops to below 1 % of its largest value)."""
    if "excavation" not in drivers:
        return []
    ex = drivers["excavation"].dropna()
    if len(ex) <= days:
        return []
    adv = ex.diff(days).fillna(0.0)
    top = float(adv.abs().max())
    if top <= 0:
        return []
    active = adv.abs() > 0.01 * top
    ends = active.index[active.shift(1, fill_value=False).to_numpy() & ~active.to_numpy()]
    return [pd.Timestamp(t) for t in ends]


def _mad_sigma(x: np.ndarray) -> float:
    return float(1.4826 * np.median(np.abs(x - np.median(x))))


def detect(residual: pd.Series, ref_sigma: float, rho: float = 0.0,
           start: pd.Timestamp | None = None, resets: list[pd.Timestamp] | tuple = (),
           k: float = K, h: float = H) -> pd.DataFrame:
    """Daily adaptive scale and CUSUM of one residual series (causal: day t uses data <= t).

    Columns: ``sigma`` (scale used), ``z`` (standardised residual), ``cusum_pos``/``cusum_neg``
    and ``alarm`` (bool). No alarm is raised before ``start`` (the end of the baseline's
    reference period) or within ``MIN_DAYS`` after a reset."""
    r = residual.dropna().astype(float)
    idx = r.index
    n = len(r)
    cols = ["sigma", "z", "cusum_pos", "cusum_neg", "alarm"]
    if n == 0:
        return pd.DataFrame(columns=cols)
    values = r.to_numpy()
    ref_sigma = max(float(ref_sigma), 1e-9)
    infl = float(np.sqrt((1 + rho) / (1 - rho))) if 0 <= rho < 1 else 1.0
    resets = sorted(pd.Timestamp(t) for t in resets)
    # DatetimeIndex.searchsorted: the index unit may be s/us/ns, Timestamps compare correctly
    reset_pos = idx.searchsorted(pd.DatetimeIndex(resets, tz=idx.tz)) if resets else []
    start_pos = 0 if start is None else int(idx.searchsorted(pd.Timestamp(start), side="right"))
    win, guard = pd.Timedelta(days=WINDOW_DAYS), pd.Timedelta(days=GUARD_DAYS)
    lo_pos = idx.searchsorted(idx - win - guard)
    hi_pos = idx.searchsorted(idx - guard)

    sigma = np.empty(n)
    z = np.empty(n)
    cp, cn = np.zeros(n), np.zeros(n)
    alarm = np.zeros(n, dtype=bool)
    sp = sn = 0.0
    mu, seg = 0.0, 0
    for i in range(n):
        while seg < len(reset_pos) and reset_pos[seg] <= i:    # a new regime starts today
            seg += 1
            sp = sn = 0.0
        seg_start = reset_pos[seg - 1] if seg else 0
        if seg and i == seg_start + MIN_DAYS:      # in-control mean of the new regime
            mu = float(np.median(values[seg_start:i]))
        lo, hi = max(lo_pos[i], seg_start), hi_pos[i]
        s = _mad_sigma(values[lo:hi]) if hi - lo >= MIN_DAYS else ref_sigma
        sigma[i] = max(s, SCALE_FLOOR * ref_sigma)
        z[i] = (values[i] - mu) / (sigma[i] * infl)
        armed = i >= start_pos and (not seg or i >= seg_start + MIN_DAYS)
        if armed:
            sp = max(0.0, sp + z[i] - k)
            sn = max(0.0, sn - z[i] - k)
        cp[i], cn[i] = sp, sn
        alarm[i] = armed and (sp > h or sn > h)
    return pd.DataFrame({"sigma": sigma, "z": z, "cusum_pos": cp, "cusum_neg": cn,
                         "alarm": alarm}, index=idx)


def episodes(alarm: pd.Series) -> list[tuple[pd.Timestamp, pd.Timestamp | None]]:
    """(start, end) of each run of alarm days; end None = still in alarm on the last day."""
    a = alarm.astype(bool).to_numpy()
    out: list[tuple[pd.Timestamp, pd.Timestamp | None]] = []
    i, n = 0, len(a)
    while i < n:
        if a[i]:
            j = i
            while j + 1 < n and a[j + 1]:
                j += 1
            out.append((alarm.index[i], None if j == n - 1 else alarm.index[j]))
            i = j + 1
        else:
            i += 1
    return out


def summary(frame: pd.DataFrame, ref_sigma: float) -> dict:
    """The current state of a ``detect`` frame, JSON-safe."""
    if frame.empty:
        return {"alarm": False, "since": None, "direction": None, "cusum": 0.0,
                "threshold": H, "sigma": None, "sigma_ratio": None}
    last = frame.iloc[-1]
    eps = episodes(frame["alarm"])
    alarm = bool(last["alarm"])
    up = float(last["cusum_pos"]) >= float(last["cusum_neg"])
    return {"alarm": alarm,
            "since": eps[-1][0].isoformat() if alarm and eps else None,
            "direction": ("up" if up else "down") if alarm else None,
            "cusum": round(float(max(last["cusum_pos"], last["cusum_neg"])), 2),
            "threshold": H,
            "sigma": round(float(last["sigma"]), 6),
            "sigma_ratio": round(float(last["sigma"]) / max(ref_sigma, 1e-9), 2)}


def zone_support(alarms: dict[str, bool], zones: dict[str, str]) -> dict[str, list[str]]:
    """For each instrument, the *other* instruments of the same (non-empty) zone in alarm."""
    out: dict[str, list[str]] = {}
    for code in alarms:
        zone = zones.get(code) or ""
        out[code] = sorted(c for c, on in alarms.items()
                           if on and c != code and zone and zones.get(c) == zone)
    return out
