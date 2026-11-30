"""Alert history: when was each instrument (and the asset) on WATCH or ALERT?

The health check (``health.assess``) only says what the status is *now*. This module replays it
day by day over the record, using only data available up to each day, and merges consecutive
WATCH / ALERT days into episodes:

    health      30-day mean residual z (>= 3 WATCH, >= 5 ALERT), significant 90-day residual
                trend (Kendall + long-run sigma rule, as in ``health``), design alert level
    quality     a fault period (step / flatline / spikes / gap, see ``faults``) within the last
                60 days -> WATCH; an episode whose only reasons are quality is ``quality``
    behaviour   early warnings of ``behaviour.assess`` (asset level)
    mspc        days where the EWMA of T2 or SPE exceeds its limit (asset level)
    self_check  model-health degradation of the behaviour model (asset level)

Causality: the HST baseline is fitted on the reference year, so residuals after the reference
year are what a live system would have computed; within the reference year a baseline does not
exist yet and only design alert levels and data quality are replayed. Episodes are segmented by
level (a WATCH run that escalates gives a WATCH episode followed by an ALERT episode); runs
separated by <= 2 days are merged. IDs are deterministic (hash of sensor, source, start).

Results cache: the daily replay is a derived result (not a model). With a results cache
attached to the accessor (``results_cache=`` on ``alert_history`` / ``behaviour.assess``, any
object with ``get(key)`` / ``put(key, value)``), each sensor's replay is stored as JSON under
``daily_status_key`` (sensor + drivers' readings, sensor configuration and the identity of the
baseline state used), so later accessors of the same data skip the replay. The JSON round trip
is exact, and a cache miss returns the same frame as a hit.
"""

from __future__ import annotations

import hashlib

import numpy as np
import pandas as pd
from scipy.stats import kendalltau

from . import store as ms
from ._json import iso, rnd
from .accessor import AssetData
from .faults import fault_periods
from .health import (
    ALERT_SIGMAS,
    RECENT_DAYS,
    TREND_DAYS,
    WATCH_SIGMAS,
    exceeds,
    normal_level,
    try_baseline,
)

GAP_TOLERANCE_DAYS = 2
QUALITY_LOOKBACK_DAYS = 60
LEVELS = {0: "OK", 1: "WATCH", 2: "ALERT"}


def _hid(*parts) -> str:
    return "al-" + hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()[:12]


# --------------------------------------------------------------------------- daily replay
def daily_status(ad: AssetData, code: str, results_cache=None) -> pd.DataFrame:
    """Per day: level (0 OK, 1 WATCH, 2 ALERT), z30 and reason flags, from data up to that day.
    Read from / written to ``results_cache`` (default ``ad.results_cache``) when there is one."""
    ms.attach_results_cache(ad, results_cache)
    return ad.memo(("daily_status", code), lambda: _cached_daily_status(ad, code))


DAILY_STATUS_VERSION = 1
_BOOL_COLS = ("limit", "quality", "residual", "trend")
_FLOAT_COLS = ("last", "z30")


def daily_status_key(ad: AssetData, code: str) -> str:
    """Results-cache key of one sensor's replay: version, sensor, readings of the sensor and the
    driver instruments, their configuration, and the identity of the baseline (the stored state
    in use, or "fit" for an in-memory fit, which the readings determine)."""
    inputs = sorted({code, *ad.driver_sensors.values()})
    parts: list = [DAILY_STATUS_VERSION, code, ms.sensor_set(ad, inputs)]
    parts += [ms.data_fingerprint(ad, [c]) for c in inputs]
    store = ms.resolve(ad, None)
    ident = "fit"
    if store is not None and ad.spec(code).role != "driver":
        from . import baseline as bl

        try:
            state = bl.baseline_state(ad, code, store)
            tw = bl.train_window(ad, state)
            ident = [bl.fingerprint_inputs(ad, code)["key"], tw["data_fingerprint"], tw["end"]]
        except ValueError:
            ident = "none"
    parts.append(ident)
    return f"alerts.daily_status/v{DAILY_STATUS_VERSION}/{code}/{ms._sha(parts)}"


def status_to_json(st: pd.DataFrame) -> dict:
    """JSON-safe form of a daily-status frame (NaN -> None); ``status_from_json`` inverts it."""
    if st.empty:
        return {"empty": True}
    out = {"start": st.index[0].isoformat(), "n": int(len(st)),
           "unit": getattr(st.index, "unit", "ns"),
           "level": [int(v) for v in st["level"].to_numpy()]}
    for c in _BOOL_COLS:
        out[c] = [bool(v) for v in st[c].to_numpy()]
    for c in _FLOAT_COLS:
        out[c] = [float(v) if np.isfinite(v) else None
                  for v in st[c].to_numpy(dtype=float)]
    return out


def status_from_json(value: dict) -> pd.DataFrame:
    if value.get("empty"):
        return pd.DataFrame(columns=["level", "z30", "residual", "trend", "quality", "limit"])
    days = pd.date_range(pd.Timestamp(value["start"]), periods=int(value["n"]), freq="D")
    days = days.as_unit(value.get("unit", "ns"))
    out = pd.DataFrame(index=days)
    out["last"] = np.array([np.nan if v is None else v for v in value["last"]], dtype=float)
    out["limit"] = np.asarray(value["limit"], dtype=bool)
    out["quality"] = np.asarray(value["quality"], dtype=bool)
    out["z30"] = np.array([np.nan if v is None else v for v in value["z30"]], dtype=float)
    out["residual"] = np.asarray(value["residual"], dtype=bool)
    out["trend"] = np.asarray(value["trend"], dtype=bool)
    out["level"] = np.asarray(value["level"], dtype=np.int64)
    return out


def _cached_daily_status(ad: AssetData, code: str) -> pd.DataFrame:
    if getattr(ad, "results_cache", None) is None:
        return _daily_status(ad, code)
    value = ms.cached_json(ad, daily_status_key(ad, code),
                           lambda: status_to_json(_daily_status(ad, code)))
    return status_from_json(value)


def _trend_flags(r: pd.Series, sigma: float, rho: float, start: int) -> np.ndarray:
    values = r.to_numpy()
    flags = np.zeros(len(values), dtype=bool)
    long_run = sigma * np.sqrt((1 + rho) / (1 - rho))
    x = np.arange(TREND_DAYS, dtype=float)
    for i in range(max(start, TREND_DAYS - 1), len(values)):
        w = values[i - TREND_DAYS + 1 : i + 1]
        if not np.isfinite(w).all():
            continue
        change = float(np.polyfit(x, w, 1)[0]) * TREND_DAYS
        if abs(change) <= 2 * long_run:
            continue
        _, p = kendalltau(x, w)
        flags[i] = bool(np.isfinite(p) and p < 0.01)
    return flags


def _daily_status(ad: AssetData, code: str) -> pd.DataFrame:
    sp = ad.spec(code)
    daily = ad.as_series(code, "D")
    if daily.dropna().empty:
        return pd.DataFrame(columns=["level", "z30", "residual", "trend", "quality", "limit"])
    last = ad.get_series(code).set_index("timestamp")["value"].resample("D").last()
    days = pd.date_range(daily.index[0], daily.index[-1], freq="D")
    out = pd.DataFrame(index=days)
    out["last"] = last.reindex(days).ffill()
    normal = normal_level(ad, code)
    out["limit"] = [exceeds(float(v), sp.alert_level, normal) if np.isfinite(v) else False
                    for v in out["last"].to_numpy()]

    quality = np.zeros(len(days), dtype=bool)
    for p in fault_periods(ad, code):
        end = days[-1] if p.end is None else p.end.normalize()
        hit = (days >= p.start.normalize()) & (
            days <= end + pd.Timedelta(days=QUALITY_LOOKBACK_DAYS))
        quality |= np.asarray(hit)
    out["quality"] = quality

    out["z30"] = np.nan
    out["residual"] = False
    out["trend"] = False
    fit = try_baseline(ad, code) if sp.role != "driver" else None
    if fit is not None:
        z = fit.residual_z().reindex(days)
        z30 = z.rolling(RECENT_DAYS, min_periods=RECENT_DAYS // 3).mean()
        live = days > fit.reference_end
        out["z30"] = np.where(live, z30, np.nan)
        out["residual"] = live & (z30.abs() >= WATCH_SIGMAS).to_numpy()
        start = int(np.searchsorted(days, fit.reference_end, side="right"))
        resid = fit.frame["residual"].reindex(days)
        out["trend"] = _trend_flags(resid, fit.residual_sigma, fit.residual_rho, start)
    level = np.where(out["quality"] | out["residual"] | out["trend"], 1, 0)
    level = np.where(out["limit"] | (out["z30"].abs() >= ALERT_SIGMAS), 2, level)
    out["level"] = level
    return out


def _reasons(row, unit: str) -> list[str]:
    reasons = []
    if row.limit:
        reasons.append("design alert level exceeded")
    if np.isfinite(row.z30) and abs(row.z30) >= WATCH_SIGMAS:
        reasons.append(f"residual {row.z30:+.1f} sigma (30-day mean)")
    if row.trend:
        reasons.append("significant unexplained residual trend (90 days)")
    if row.quality:
        reasons.append("data quality finding within the last 60 days")
    return reasons


def segments(levels: np.ndarray, gap: int = GAP_TOLERANCE_DAYS) -> list[tuple[int, int, int]]:
    """(start, end, level) runs of level >= 1; dips of <= ``gap`` days are bridged."""
    lv = levels.astype(int).copy()
    n = len(lv)
    # bridge short dips: a gap of <= gap days between two runs of at least level L becomes L
    for target in (2, 1):
        idx = np.flatnonzero(lv >= target)
        for a, b in zip(idx[:-1], idx[1:], strict=False):
            if 1 < b - a <= gap + 1:
                lv[a + 1 : b] = np.maximum(lv[a + 1 : b], target)
    out = []
    i = 0
    while i < n:
        if lv[i] == 0:
            i += 1
            continue
        j = i
        while j + 1 < n and lv[j + 1] == lv[i]:
            j += 1
        out.append((i, j, int(lv[i])))
        i = j + 1
    return out


def sensor_episodes(ad: AssetData, code: str) -> list[dict]:
    st = daily_status(ad, code)
    if st.empty:
        return []
    days = st.index
    unit = ad.spec(code).unit
    out = []
    for a, b, level in segments(st["level"].to_numpy()):
        part = st.iloc[a : b + 1]
        reasons: list[str] = []
        for row in part.itertuples():
            for r in _reasons(row, unit):
                key = r.split(" ")[0] + r.split(" ")[1]
                if not any(x.split(" ")[0] + x.split(" ")[1] == key for x in reasons):
                    reasons.append(r)
        quality_only = bool(part["quality"].all()) and not (
            part["residual"].any() or part["trend"].any() or part["limit"].any())
        z = part["z30"].to_numpy()
        peak = float(z[np.nanargmax(np.abs(z))]) if np.isfinite(z).any() else None
        source = "quality" if quality_only else "health"
        start = days[a]
        out.append({"id": _hid(code, source, start.isoformat()), "sensor_code": code,
                    "source": source, "level": LEVELS[level], "start": iso(start),
                    "end": None if b == len(days) - 1 else iso(days[b] + pd.Timedelta(days=1)),
                    "title": f"{code} {LEVELS[level]}: {reasons[0] if reasons else 'status'}",
                    "reasons": reasons[:5], "peak_z": rnd(peak, 2)})
    return out


# --------------------------------------------------------------------------- asset level
def asset_episodes(ad: AssetData, behaviour: dict | None) -> list[dict]:
    if not behaviour or not behaviour.get("mspc", {}).get("timestamps"):
        return []
    out = []
    for w in behaviour.get("warnings", []):
        out.append({"id": _hid("asset", "behaviour", w["id"]), "sensor_code": None,
                    "source": "behaviour", "level": w["level"], "start": w["raised_at"],
                    "end": None, "title": w["title"],
                    "reasons": [w["detail"], *w["evidence"]][:5], "peak_z": None})
    ew = behaviour.get("mspc_ewma") or {}
    if ew.get("t2_ratio"):
        days = pd.DatetimeIndex(pd.to_datetime(behaviour["mspc"]["timestamps"]))
        ratio = np.fmax(np.asarray(ew["t2_ratio"], dtype=float),
                        np.asarray(ew["spe_ratio"], dtype=float))
        ref_end = pd.Timestamp(behaviour.get("reference_end", days[0]))
        live = np.asarray(days > ref_end)
        level = np.where(live & (ratio > 1.0), 1, 0)
        level = np.where(live & (ratio > 3.0), 2, level)
        for a, b, lv in segments(level):
            if b - a < 2:                     # at least 3 days out of control
                continue
            peak = float(np.nanmax(ratio[a : b + 1]))
            out.append({"id": _hid("asset", "mspc", days[a].isoformat()), "sensor_code": None,
                        "source": "mspc", "level": LEVELS[lv], "start": iso(days[a]),
                        "end": None if b == len(days) - 1 else iso(days[b]
                                                                    + pd.Timedelta(days=1)),
                        "title": f"MSPC {'ALERT' if lv == 2 else 'WATCH'}: asset behaviour out "
                                 f"of statistical control",
                        "reasons": [f"EWMA of T2/SPE peaked at {peak:.1f} x its limit"],
                        "peak_z": None})
    mh = behaviour.get("model_health") or {}
    if mh.get("status") in ("degraded", "retrain_recommended"):
        start = pd.Timestamp(mh["last_updated"]) - pd.Timedelta(days=60)
        out.append({"id": _hid("asset", "self_check", mh["status"]), "sensor_code": None,
                    "source": "self_check", "level": "WATCH", "start": iso(start), "end": None,
                    "title": f"Behaviour model {mh['status'].replace('_', ' ')}",
                    "reasons": list(mh.get("notes", []))[:5], "peak_z": None})
    return out


def alert_history(ad: AssetData, include_behaviour: bool = True,
                  results_cache=None) -> list[dict]:
    """schemas.AlertEpisode dicts (without acknowledgement fields), sorted by start.

    ``results_cache`` (``get(key)`` / ``put(key, value)``, JSON-safe values): the per-sensor
    daily replays are read from / written to it (it is attached to the accessor)."""
    ms.attach_results_cache(ad, results_cache)

    def build() -> list[dict]:
        episodes = []
        for code in ad.list_codes(include_drivers=False):
            episodes += sensor_episodes(ad, code)
        if include_behaviour:
            from .behaviour import assess

            try:
                episodes += asset_episodes(ad, assess(ad))
            except ValueError:
                pass
        return sorted(episodes, key=lambda e: (e["start"], e["sensor_code"] or ""))
    return ad.memo(("alert_history", include_behaviour), build)


def first_alert(ad: AssetData, codes, after: pd.Timestamp | None = None,
                level: str = "ALERT") -> pd.Timestamp | None:
    """First day any of ``codes`` reaches ``level`` in the health replay (scoring helper)."""
    best = None
    rank = 2 if level == "ALERT" else 1
    for code in codes:
        if not ad.has(code):
            continue
        st = daily_status(ad, code)
        hit = st.index[(st["level"] >= rank).to_numpy()]
        if after is not None:
            hit = hit[hit >= after]
        if len(hit) and (best is None or hit[0] < best):
            best = hit[0]
    return best
