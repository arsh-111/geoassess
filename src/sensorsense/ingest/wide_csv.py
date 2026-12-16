"""Wide multi-channel CSV (SHM / data-logger export) -> ``Channel``s, driven by a channel map.

The CSV has one timestamp column and one column per channel. The JSON channel map says what
each column is:

    {
      "timestamp_column": "time",          # default "timestamp"
      "timezone": "UTC",                   # IANA name or UTC offset of naive timestamps
      "source": "Bridge X logger export 2025",
      "channels": {
        "SG_span2":  {"kind": "strain_gauge", "code": "SG-01", "zone": "span 2",
                      "position": [12.0, 0.0, -1.5], "scale": 1.0, "offset": 0.0},
        "T_air":     {"kind": "air_temperature"},
        "Disp_brg1": {"kind": "joint_meter", "scale": 1000.0, "description": "bearing 1 (m->mm)"}
      }
    }

``value = raw * scale + offset`` converts to the kind's unit (see ``/api/v1/sensor-kinds``).
Columns not in the map are ignored and reported. Readings finer than hourly are averaged per
hour (high-rate acceleration should be reduced to a per-interval statistic such as RMS or peak
before import: SensorSense analyses slow structural response, not modal dynamics).
"""

from __future__ import annotations

import pandas as pd

from .channels import Channel, to_hourly

ALLOWED = {"kind", "code", "zone", "position", "scale", "offset", "description"}


def parse(csv_path, channel_map: dict) -> tuple[list[Channel], dict]:
    _check_map(channel_map)
    frame = pd.read_csv(csv_path)
    return map_frame(frame, channel_map, getattr(csv_path, "name", str(csv_path)))


def _check_map(channel_map: dict) -> None:
    if not isinstance(channel_map, dict) or not isinstance(channel_map.get("channels"), dict) \
            or not channel_map["channels"]:
        raise ValueError("channel map needs a non-empty 'channels' object")


def map_frame(frame: pd.DataFrame, channel_map: dict, source_name: str,
              ts_col: str | None = None) -> tuple[list[Channel], dict]:
    """Turn a wide frame (one timestamp column, one column per channel) into ``Channel``s with
    the channel map. Shared by every wide format (CSV, Campbell TOA5, REST JSON)."""
    _check_map(channel_map)
    ts_col = ts_col or channel_map.get("timestamp_column", "timestamp")
    if ts_col not in frame:
        raise ValueError(f"no timestamp column '{ts_col}'")
    index = pd.DatetimeIndex(pd.to_datetime(frame[ts_col], errors="raise"))
    tz = channel_map.get("timezone", "UTC")
    if index.tz is None:
        index = index.tz_localize(tz)
    index = index.tz_convert("UTC").tz_localize(None)
    missing = sorted(set(channel_map["channels"]) - set(frame.columns))
    if missing:
        raise ValueError(f"channel map names column(s) not in the data: {', '.join(missing)}")
    channels = []
    for col, spec in channel_map["channels"].items():
        extra = set(spec) - ALLOWED
        if extra:
            raise ValueError(f"{col}: unknown key(s) {sorted(extra)}")
        if "kind" not in spec:
            raise ValueError(f"{col}: 'kind' is required")
        raw = pd.to_numeric(frame[col], errors="coerce")
        values = pd.Series(raw.to_numpy() * float(spec.get("scale", 1.0))
                           + float(spec.get("offset", 0.0)), index)
        kind = spec["kind"]
        pos = spec.get("position")
        if pos is not None and len(pos) != 3:
            raise ValueError(f"{col}: position must be [east, north, up] in metres")
        notes = [f"column '{col}' of {source_name}"]
        if spec.get("scale", 1.0) != 1.0 or spec.get("offset", 0.0) != 0.0:
            notes.append(f"converted: raw * {spec.get('scale', 1.0)} + {spec.get('offset', 0.0)}")
        dropped = int(raw.isna().sum())
        if dropped:
            notes.append(f"{dropped} non-numeric value(s) dropped")
        channels.append(Channel(kind=kind, series=to_hourly(values, kind),
                                code=spec.get("code"), zone=spec.get("zone", ""),
                                position=None if pos is None else tuple(map(float, pos)),
                                description=spec.get("description", col)[:200], notes=notes))
    ignored = sorted(set(frame.columns) - set(channel_map["channels"]) - {ts_col})
    return channels, {"ignored_columns": ignored, "source": channel_map.get("source", "")}
