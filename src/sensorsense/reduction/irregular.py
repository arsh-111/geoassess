"""Irregular and manual readings resampled to the analysis frequency with an explicit gap mask.

Raw timestamps are kept as they are; this only builds the binned view the analytics use.

Rules (bins are labelled by their start, e.g. midnight for daily bins):
    * a bin that contains readings takes their mean (actual data, never interpolated);
    * an empty bin is linearly interpolated in time, at the bin label, between the last reading
      before it and the first reading after it, but only when those two readings are at most
      ``max_gap`` apart (time-weighted linear interpolation, nothing fancier);
    * otherwise the bin is a gap: value None, ``gap_mask`` True. This includes empty bins before
      the first and after the last reading (no extrapolation).

So there is never interpolation across a gap longer than ``max_gap``.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .calibration import to_index, to_ts
from .provenance import make_provenance

# weekly-to-monthly manual visits (<= ~36 days apart); a missed visit (> 40 days) is a gap
DEFAULT_MAX_GAP = pd.Timedelta(days=40)


def resample_irregular(timestamps, values, freq: str = "D",
                       max_gap: pd.Timedelta = DEFAULT_MAX_GAP, start=None, end=None) -> dict:
    """Returns ``{"timestamps": DatetimeIndex, "values": list[float | None],
    "gap_mask": list[bool], "observed": list[bool]}`` (observed = the bin holds a reading).
    Inputs are not modified."""
    ts = to_index(timestamps)
    v = np.asarray(list(values), dtype=float)
    ok = ~np.isnan(v)
    ts, v = ts[ok], v[ok]
    order = np.argsort(ts.asi8, kind="stable")
    ts, v = ts[order], v[order]
    if len(ts) == 0 and (start is None or end is None):
        return {"timestamps": pd.DatetimeIndex([]), "values": [], "gap_mask": [],
                "observed": []}
    lo = to_ts(start) if start is not None else ts[0]
    hi = to_ts(end) if end is not None else ts[-1]
    bins = pd.date_range(pd.Timestamp(lo).floor(freq), pd.Timestamp(hi).floor(freq), freq=freq)
    if len(ts):
        s = pd.Series(v, index=ts)
        binned = s.groupby(s.index.floor(freq)).mean().reindex(bins)
    else:
        binned = pd.Series(np.nan, index=bins)
    out_v = binned.to_numpy(dtype=float).copy()
    observed = ~np.isnan(out_v)
    gap = np.zeros(len(bins), dtype=bool)
    t = ts.asi8.astype(float)
    b = bins.asi8.astype(float)
    pos = np.searchsorted(t, b, side="right")        # first reading strictly after the label
    for i in np.flatnonzero(~observed):
        p = pos[i]
        if p == 0 or p >= len(t):
            gap[i] = True
            continue
        t0, t1 = t[p - 1], t[p]
        if t1 - t0 > max_gap.value:
            gap[i] = True
            continue
        w = (b[i] - t0) / (t1 - t0) if t1 > t0 else 0.0
        out_v[i] = v[p - 1] + w * (v[p] - v[p - 1])
    values_out = [None if g else float(x) for g, x in zip(gap, out_v, strict=False)]
    return {"timestamps": bins, "values": values_out, "gap_mask": gap.tolist(),
            "observed": observed.tolist()}


def gap_intervals(timestamps, max_gap: pd.Timedelta = DEFAULT_MAX_GAP
                  ) -> list[tuple[pd.Timestamp, pd.Timestamp]]:
    """``(after, before)`` pairs of consecutive readings more than ``max_gap`` apart: the open
    intervals inside which nothing may be interpolated."""
    ts = to_index(timestamps).sort_values()
    out = []
    for a, b in zip(ts[:-1], ts[1:], strict=False):
        if b - a > max_gap:
            out.append((a, b))
    return out


def reduce_manual(sensor_code: str, readings, freq: str = "D",
                  max_gap: pd.Timedelta = DEFAULT_MAX_GAP) -> dict:
    """Manual readings (frame or list of ManualReading-shaped dicts) -> the binned series.

    Returns ``{"frame": DataFrame[timestamp, value] of the non-gap bins, "resampled":
    resample_irregular(...) output, "gaps": gap_intervals, "known_changes": probe changes,
    "provenance": ...}``. The audit fields (reader_id, probe_serial, notes) stay on the raw
    readings; a probe change is a known change."""
    from .calibration import known_changes

    df = readings.copy() if isinstance(readings, pd.DataFrame) else pd.DataFrame(list(readings))
    if df.empty:
        res = resample_irregular([], [], freq, max_gap)
        frame = pd.DataFrame({"timestamp": pd.to_datetime([]), "value": []})
        changes: list[dict] = []
        gaps: list = []
    else:
        df = df.assign(timestamp=to_index(df["timestamp"])).sort_values("timestamp",
                                                                        kind="stable")
        res = resample_irregular(df["timestamp"], df["value"], freq, max_gap)
        keep = ~np.asarray(res["gap_mask"], dtype=bool)
        frame = pd.DataFrame({"timestamp": res["timestamps"][keep],
                              "value": np.asarray(res["values"], dtype=object)[keep]
                              .astype(float)})
        serials = df["probe_serial"] if "probe_serial" in df else [None] * len(df)
        changes = known_changes((), zip(df["timestamp"], serials, strict=False))
        gaps = gap_intervals(df["timestamp"], max_gap)
    prov = make_provenance("reduced", "irregular_resample",
                           {"freq": freq, "max_gap_days": max_gap / pd.Timedelta(days=1),
                            "within_gap": "bin mean; empty bins time-weighted linear "
                                          "interpolation between neighbouring readings",
                            "beyond_gap": "None (gap_mask True), no interpolation"},
                           [sensor_code],
                           [f"{len(gaps)} gap(s) longer than "
                            f"{max_gap / pd.Timedelta(days=1):g} days left empty"])
    return {"frame": frame, "resampled": res, "gaps": gaps, "known_changes": changes,
            "provenance": prov}
