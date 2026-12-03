"""Pure TARP / envelope evaluation (backend fallback).

ml-engineer owns the reference implementation in ``analytics/tarp.py``; ``design.py`` uses it
when it is published and falls back to this module otherwise (and if it fails). The rules are
the tarp-escalation skill's:

- Envelope: linear interpolation between points; outside the x-range "not covered" (no
  extrapolation). Margin = distance to the nearest bound, negative outside.
- Value triggers ``>=`` / ``<=`` on the reading or on the envelope margin; rate triggers on the
  least-squares slope (units/day) over a trailing window.
- Persistence: a trigger fires only when its condition has held continuously for
  ``persistence_hours``. The level at a time is the highest level with a fired trigger.
- Hysteresis on de-escalation: drop a level only after its conditions have been clear for the
  level's persistence period.
- Readings flagged faulty still evaluate; a crossing near one carries ``data_quality_caveat``.

Inputs are naive-UTC timestamps (like the accessor's frames).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

DAY_S = 86_400.0


def _secs(ts) -> np.ndarray:
    idx = pd.DatetimeIndex(pd.to_datetime(ts))
    if idx.tz is not None:
        idx = idx.tz_convert("UTC").tz_localize(None)
    return idx.values.astype("datetime64[s]").astype(np.int64).astype(float)


def _x_values(envelope: dict) -> np.ndarray:
    xs = [p["x"] for p in envelope["points"]]
    if envelope.get("basis") == "time":
        return _secs(xs)
    return np.asarray(xs, dtype=float)


def envelope_bands(envelope: dict, ts, load: np.ndarray | None = None
                   ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(expected, lower, upper) at each timestamp; NaN where the envelope does not cover it.
    ``load``: the driver value at each timestamp (basis "load")."""
    pts = envelope["points"]
    x = _x_values(envelope)
    order = np.argsort(x, kind="stable")
    x = x[order]
    cols = [np.asarray([pts[i][k] for i in order], dtype=float)
            for k in ("expected", "lower", "upper")]
    if envelope.get("basis") == "time":
        q = _secs(ts)
    else:
        q = (np.full(len(ts), np.nan) if load is None else np.asarray(load, dtype=float))
    out = []
    covered = np.isfinite(q) & (q >= x[0]) & (q <= x[-1])
    for c in cols:
        v = np.full(len(q), np.nan)
        if covered.any():
            v[covered] = np.interp(q[covered], x, c)
        out.append(v)
    return out[0], out[1], out[2]


def margin(values: np.ndarray, lower: np.ndarray, upper: np.ndarray) -> np.ndarray:
    """Distance to the nearest bound (positive inside, negative outside, NaN not covered)."""
    with np.errstate(invalid="ignore"):
        return np.minimum(upper - values, values - lower)


def position(value: float | None, lower: float, upper: float) -> tuple[str, float | None]:
    if value is None or not np.isfinite(value):
        return "not_covered", None
    if not (np.isfinite(lower) and np.isfinite(upper)):
        return "not_covered", None
    m = float(min(upper - value, value - lower))
    if value > upper:
        return "above", m
    if value < lower:
        return "below", m
    return "inside", m


def rate_per_day(t_s: np.ndarray, y: np.ndarray, window_days: float) -> np.ndarray:
    """Trailing least-squares slope (units/day) over ``window_days`` (NaN with < 3 points)."""
    n = len(t_s)
    out = np.full(n, np.nan)
    if n < 3:
        return out
    ok = np.isfinite(y)
    t = np.where(ok, (t_s - t_s[0]) / DAY_S, 0.0)
    yy = np.where(ok, y, 0.0)
    w = ok.astype(float)
    c = [np.concatenate([[0.0], np.cumsum(a)]) for a in (w, t * w, t * t * w, yy, t * yy)]
    j0 = np.searchsorted(t_s, t_s - window_days * DAY_S, side="left")
    j1 = np.arange(1, n + 1)
    sn, st, stt, sy, sty = (a[j1] - a[j0] for a in c)
    den = sn * stt - st * st
    with np.errstate(invalid="ignore", divide="ignore"):
        slope = (sn * sty - st * sy) / den
    good = (sn >= 3) & (den > 1e-12)
    out[good] = slope[good]
    return out


def persisted(cond: np.ndarray, t_s: np.ndarray, hours: float) -> np.ndarray:
    """True where ``cond`` has held continuously for at least ``hours``."""
    if hours <= 0 or not len(cond):
        return cond.copy()
    start = np.where(cond & ~np.concatenate([[False], cond[:-1]]), t_s, np.nan)
    run_start = pd.Series(start).ffill().to_numpy()
    with np.errstate(invalid="ignore"):
        return cond & (t_s - run_start >= hours * 3600.0)


def describe(trigger: dict) -> str:
    basis = "envelope margin" if trigger.get("basis") == "envelope_margin" else "reading"
    if trigger["kind"] == "rate":
        text = (f"rate of {basis} {trigger['operator']} {trigger['threshold']:g}/day over "
                f"{float(trigger.get('window_days') or 1):g} d")
    else:
        text = f"{basis} {trigger['operator']} {trigger['threshold']:g}"
    p = float(trigger.get("persistence_hours") or 0)
    return text + (f" for {p:g} h" if p > 0 else "")


def evaluate(plan: dict | None, frame: pd.DataFrame, envelope: dict | None = None,
             load: pd.Series | None = None, faulty=None) -> dict:
    """Level time series and crossings of one instrument.

    plan: ``{"levels": [TarpLevelDef dicts]}``; frame: ``timestamp, value`` (naive UTC);
    load: driver series (naive-UTC index) for a "load" envelope; faulty: timestamps of readings
    flagged by quality checks. Returns ``timestamps, rank (array), level, rank_now, since,
    crossings, envelope, envelope_margin, levels``.
    """
    frame = frame.dropna(subset=["timestamp"]).sort_values("timestamp")
    ts = pd.DatetimeIndex(frame["timestamp"])
    y = frame["value"].to_numpy(dtype=float)
    t_s = _secs(ts)
    out: dict = {"timestamps": ts, "rank": np.zeros(len(ts), dtype=int), "crossings": [],
                 "level": None, "rank_now": None, "since": None, "levels": [],
                 "envelope": "none", "envelope_margin": None}
    marg = None
    if envelope:
        load_v = None
        if envelope.get("basis") == "load" and load is not None and len(load):
            ls = load.dropna()
            load_v = np.interp(t_s, _secs(ls.index), ls.to_numpy(dtype=float),
                               left=np.nan, right=np.nan) if len(ls) else None
        _, lo, up = envelope_bands(envelope, ts, load_v)
        marg = margin(y, lo, up)
        if len(y):
            out["envelope"], out["envelope_margin"] = position(y[-1], lo[-1], up[-1])
        else:
            out["envelope"] = "not_covered"
    if not plan or not plan.get("levels"):
        return out
    levels = sorted(plan["levels"], key=lambda lv: int(lv["rank"]))
    out["levels"] = [lv["name"] for lv in levels]
    n, k = len(ts), len(levels)
    if n == 0:
        out["level"], out["rank_now"] = levels[0]["name"], int(levels[0]["rank"])
        return out
    raw = np.zeros((k, n), dtype=bool)
    fired = np.zeros((k, n), dtype=bool)
    first_trigger: list[list[tuple[np.ndarray, str, np.ndarray]]] = []
    clear_h = np.zeros(k)
    rate_cache: dict[tuple, np.ndarray] = {}
    for li, lv in enumerate(levels):
        per = []
        for trg in lv.get("triggers") or []:
            basis = trg.get("basis", "reading")
            series = y if basis == "reading" else (marg if marg is not None
                                                  else np.full(n, np.nan))
            if trg["kind"] == "rate":
                key = (basis, float(trg.get("window_days") or 1.0))
                if key not in rate_cache:
                    rate_cache[key] = rate_per_day(t_s, series, key[1])
                series = rate_cache[key]
            thr = float(trg["threshold"])
            with np.errstate(invalid="ignore"):
                cond = series >= thr if trg["operator"] == ">=" else series <= thr
            cond = cond & np.isfinite(series)
            hrs = float(trg.get("persistence_hours") or 0)
            p = persisted(cond, t_s, hrs)
            raw[li] |= cond
            fired[li] |= p
            clear_h[li] = max(clear_h[li], hrs)
            per.append((p, describe(trg), series))
        first_trigger.append(per)
    faulty_s = np.sort(_secs(faulty)) if faulty is not None and len(faulty) else None

    def crossing(i: int, frm: int, to: int, trig: str, value: float | None) -> dict:
        caveat = False
        if faulty_s is not None:
            look = max(3600.0, max(clear_h[to], clear_h[frm]) * 3600.0)
            j = np.searchsorted(faulty_s, t_s[i] - look, side="left")
            caveat = bool(j < len(faulty_s) and faulty_s[j] <= t_s[i])
        return {"at": ts[i], "from_level": levels[frm]["name"], "to_level": levels[to]["name"],
                "trigger": trig, "value": None if value is None or not np.isfinite(value)
                else round(float(value), 6), "data_quality_caveat": caveat}

    cur, clear_start, since = 0, None, None
    rank = np.zeros(n, dtype=int)
    crossings = []
    target_all = np.zeros(n, dtype=int)
    for li in range(1, k):
        target_all[fired[li]] = li
    for i in range(n):
        target = int(target_all[i])
        if target > cur:
            trig, val = "", None
            for p, text, series in first_trigger[target]:
                if p[i]:
                    trig, val = text, series[i]
                    break
            crossings.append(crossing(i, cur, target, trig, val))
            cur, clear_start, since = target, None, ts[i]
        elif target < cur:
            if raw[cur, i]:
                clear_start = None
            else:
                if clear_start is None:
                    clear_start = t_s[i]
                if t_s[i] - clear_start >= clear_h[cur] * 3600.0:
                    crossings.append(crossing(i, cur, target,
                                              f"{levels[cur]['name']} conditions clear", y[i]))
                    cur, clear_start, since = target, None, ts[i]
        else:
            clear_start = None
        rank[i] = cur
    out["rank"] = np.asarray([int(levels[r]["rank"]) for r in rank])
    out["crossings"] = crossings
    out["level"], out["rank_now"] = levels[cur]["name"], int(levels[cur]["rank"])
    out["since"] = since
    return out
