"""Instrument / telemetry fault periods over the whole record (not just the recent window).

``quality.check_quality`` answers "is anything wrong with this instrument *now*" on the last
60 days. The behaviour pipeline and the alert replay also need *when* a fault started and ended,
so this module scans the full hourly record with the same rules:

    flatline   >= 24 h of identical readings                    period = the run
    spikes     readings far from both neighbours (10 sigma)     period = a burst of spikes
                                                                (gaps <= 7 days merged)
    step       persistent hour-to-hour offset (6 sigma)         period = step -> end of record
    gap        no readings for > 48 h                           period = the gap

A fault period ``(kind, start, end)`` is purely a statement about the data; whether a period
is corrected is decided by the behaviour pipeline.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .accessor import AssetData
from .quality import FLATLINE_HOURS, SKIPPED_CHECKS, SPIKE_SIGMAS, STEP_SIGMAS, _diff_sigma

SPIKE_MERGE_DAYS = 7
GAP_FAULT_HOURS = 48
STEP_WINDOW = 48


@dataclass(frozen=True)
class FaultPeriod:
    code: str
    kind: str                 # flatline | spikes | step | gap
    start: pd.Timestamp
    end: pd.Timestamp | None  # None = persists to the end of the record
    detail: str


def _flatlines(code: str, ts: np.ndarray, v: np.ndarray) -> list[FaultPeriod]:
    out = []
    same = np.concatenate([[False], v[1:] == v[:-1]])
    i, n = 0, len(v)
    while i < n:
        if not same[i]:
            i += 1
            continue
        j = i
        while j < n and same[j]:
            j += 1
        run = j - i + 1                                  # includes the first reading
        if run >= FLATLINE_HOURS:
            end = None if j == n else pd.Timestamp(ts[j - 1])
            out.append(FaultPeriod(code, "flatline", pd.Timestamp(ts[i - 1]), end,
                                   f"{run} h of identical readings ({v[i]:.3f})"))
        i = j
    return out


def _spikes(code: str, ts: np.ndarray, v: np.ndarray) -> list[FaultPeriod]:
    if len(v) < 3:
        return []
    sigma = _diff_sigma(v)
    jin, jout = v[1:-1] - v[:-2], v[2:] - v[1:-1]
    hit = ((np.abs(jin) > SPIKE_SIGMAS * sigma) & (np.abs(jout) > SPIKE_SIGMAS * sigma)
           & (np.sign(jin) != np.sign(jout)))
    times = [pd.Timestamp(ts[i + 1]) for i in np.flatnonzero(hit)]
    out: list[FaultPeriod] = []
    group: list[pd.Timestamp] = []
    for t in times + [None]:
        if group and (t is None or t - group[-1] > pd.Timedelta(days=SPIKE_MERGE_DAYS)):
            out.append(FaultPeriod(code, "spikes", group[0], group[-1] + pd.Timedelta(days=1),
                                   f"{len(group)} isolated spike(s)"))
            group = []
        if t is not None:
            group.append(t)
    return out


def _steps(code: str, ts: np.ndarray, v: np.ndarray) -> list[FaultPeriod]:
    w = STEP_WINDOW
    if len(v) < 2 * w + 2:
        return []
    sigma = _diff_sigma(v)
    d = np.diff(v)
    out = []
    for i in np.flatnonzero(np.abs(d) > STEP_SIGMAS * sigma):
        if i < w or i + 1 + w > len(v):
            continue
        before = np.median(v[i - w + 1 : i + 1])
        after = np.median(v[i + 1 : i + 1 + w])
        if abs((after - before) - d[i]) < 0.5 * abs(d[i]):
            out.append(FaultPeriod(code, "step", pd.Timestamp(ts[i + 1]), None,
                                   f"persistent offset of {d[i]:+.3f}"))
    return out


def _gaps(code: str, ts: np.ndarray) -> list[FaultPeriod]:
    dt = np.diff(ts) / np.timedelta64(1, "h")
    return [FaultPeriod(code, "gap", pd.Timestamp(ts[i]), pd.Timestamp(ts[i + 1]),
                        f"{int(dt[i]) - 1} h without readings")
            for i in np.flatnonzero(dt > GAP_FAULT_HOURS)]


def fault_periods(ad: AssetData, code: str) -> list[FaultPeriod]:
    """All fault periods of one instrument over its full record, sorted by start."""
    def build() -> list[FaultPeriod]:
        df = ad.get_series(code)
        if df.empty:
            return []
        ts, v = df["timestamp"].to_numpy(), df["value"].to_numpy()
        skipped = SKIPPED_CHECKS.get(ad.spec(code).kind, set())
        found = _gaps(code, ts)
        if "flatline" not in skipped:
            found += _flatlines(code, ts, v)
        if "spikes" not in skipped:
            found += _spikes(code, ts, v)
        if "step" not in skipped:
            found += _steps(code, ts, v)
        return sorted(found, key=lambda f: f.start)
    return ad.memo(("fault_periods", code), build)


def active_on(periods: list[FaultPeriod], day: pd.Timestamp,
              lookback_days: int = 0) -> list[FaultPeriod]:
    """Periods overlapping ``(day - lookback_days, day]`` (end of the day inclusive)."""
    day_end = day + pd.Timedelta(days=1)
    lo = day - pd.Timedelta(days=lookback_days)
    return [p for p in periods if p.start < day_end and (p.end is None or p.end >= lo)]
