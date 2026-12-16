"""USGS Water Services RDB files (instantaneous values ``/nwis/iv`` or daily values ``/nwis/dv``,
``format=rdb``) -> ``Channel``s.

The RDB layout: ``#`` comment lines, a header row, a column-format row (``5s 15s 20d ...``),
then tab-separated data. Columns: ``agency_cd``, ``site_no``, ``datetime``, ``tz_cd`` (IV only),
then one value column per time series, ``<ts_id>_<parameter>`` (IV) or
``<ts_id>_<parameter>_<statistic>`` (DV), each followed by a ``..._cd`` qualifier column
(``P`` provisional, ``A`` approved, ``Eqp``, ``Ice``, ``***`` ...). Non-numeric values (gaps,
equipment flags) are dropped; the number dropped is kept in the channel notes.

Only parameters in ``PARAMETERS`` are mapped (unit-converted to the SensorSense kind's unit);
others are listed as skipped. Timestamps are converted to UTC from ``tz_cd``.
"""

from __future__ import annotations

import io
import re

import pandas as pd

from ..contracts.catalog import SENSOR_KINDS
from .channels import Channel, to_hourly

FT = 0.3048
# parameter code -> (kind, converter, description)
PARAMETERS: dict[str, tuple[str, object, str]] = {
    "00062": ("water_level", lambda v: v * FT, "reservoir water surface elevation"),
    "62614": ("water_level", lambda v: v * FT, "lake/reservoir elevation above NGVD 1929"),
    "62615": ("water_level", lambda v: v * FT, "lake/reservoir elevation above NAVD 1988"),
    "00065": ("water_level", lambda v: v * FT, "gage height"),
    "00045": ("rain_gauge", lambda v: v * 25.4, "precipitation"),
    "00020": ("air_temperature", lambda v: v, "air temperature"),
    "00021": ("air_temperature", lambda v: (v - 32.0) * 5.0 / 9.0, "air temperature (from degF)"),
    "62610": ("standpipe", lambda v: v * FT, "groundwater level above NGVD 1929"),
    "62611": ("standpipe", lambda v: v * FT, "groundwater level above NAVD 1988"),
    # depth below land surface -> level relative to land surface (negative = below), so that a
    # rising water table reads as a rising value like the other level kinds
    "72019": ("standpipe", lambda v: -v * FT, "groundwater level relative to land surface"),
}
TZ_HOURS = {"UTC": 0, "GMT": 0, "AST": -4, "ADT": -3, "EST": -5, "EDT": -4, "CST": -6,
            "CDT": -5, "MST": -7, "MDT": -6, "PST": -8, "PDT": -7, "AKST": -9, "AKDT": -8,
            "HST": -10, "SST": -11, "ChST": 10}
_VALUE_COL = re.compile(r"^(\d+)_(\d{5})(?:_(\d{5}))?$")


def read_rdb(text: str) -> tuple[pd.DataFrame, list[str]]:
    """Parse RDB text into a frame of strings (format row removed) and the comment lines."""
    lines = text.splitlines()
    comments = [ln[1:].strip() for ln in lines if ln.startswith("#")]
    body = [ln for ln in lines if ln.strip() and not ln.startswith("#")]
    if len(body) < 2:
        raise ValueError("not a USGS RDB file: no header and format rows")
    header, fmt = body[0].split("\t"), body[1].split("\t")
    if len(fmt) != len(header) or not all(re.fullmatch(r"\d+[sdn]", f) for f in fmt):
        raise ValueError("not a USGS RDB file: the second row is not a column-format row")
    frame = pd.read_csv(io.StringIO("\n".join([body[0], *body[2:]])), sep="\t", dtype=str,
                        keep_default_na=False)
    return frame, comments


def _utc(frame: pd.DataFrame) -> pd.DatetimeIndex:
    local = pd.to_datetime(frame["datetime"], errors="raise")
    if "tz_cd" not in frame:                                   # daily values: dates, UTC
        return pd.DatetimeIndex(local)
    unknown = sorted(set(frame["tz_cd"]) - set(TZ_HOURS))
    if unknown:
        raise ValueError(f"unknown time zone code(s) {unknown} in tz_cd")
    offset = pd.to_timedelta(frame["tz_cd"].map(TZ_HOURS), unit="h")
    return pd.DatetimeIndex(local - offset)


def parse(text: str) -> tuple[list[Channel], dict]:
    """Channels of an RDB file and a report ``{site, sites, skipped, comments}``."""
    frame, comments = read_rdb(text)
    for col in ("site_no", "datetime"):
        if col not in frame:
            raise ValueError(f"RDB file has no '{col}' column")
    if frame.empty:
        raise ValueError("RDB file has no data rows")
    sites = sorted(set(frame["site_no"]))
    index = _utc(frame)
    channels: list[Channel] = []
    skipped: list[str] = []
    seen: set[str] = set()
    for col in frame.columns:
        m = _VALUE_COL.match(col)
        if m is None:
            continue
        ts_id, param, stat = m.groups()
        if param not in PARAMETERS:
            skipped.append(f"{col} (parameter {param} not mapped)")
            continue
        kind, conv, label = PARAMETERS[param]
        # an asset measures each driver once; response instruments may repeat per parameter
        key = kind if SENSOR_KINDS[kind]["role"] == "driver" else param
        if key in seen:
            skipped.append(f"{col} (another series already provides {key}; the first is used)")
            continue
        raw = pd.to_numeric(frame[col], errors="coerce")
        values = pd.Series(conv(raw.to_numpy()), index)
        dropped = int(raw.isna().sum())
        provisional = int((frame.get(col + "_cd", pd.Series(dtype=str))
                           .str.contains("P", regex=False)).sum())
        series = to_hourly(values, kind)
        if series.empty:
            skipped.append(f"{col} (no numeric values)")
            continue
        seen.add(key)
        notes = [f"USGS site {', '.join(sites)}, parameter {param} ({label}), time series "
                 f"{ts_id}" + (f", statistic {stat}" if stat else "")]
        if dropped:
            notes.append(f"{dropped} non-numeric value(s) dropped (gaps / equipment flags)")
        if provisional:
            notes.append(f"{provisional} provisional value(s) (subject to revision)")
        channels.append(Channel(kind=kind, series=series, notes=notes,
                                description=f"USGS {sites[0]} {label}"[:200]))
    if not channels:
        raise ValueError("no mapped USGS parameter in the file (mapped: "
                         f"{', '.join(sorted(PARAMETERS))})")
    return channels, {"site": sites[0], "sites": sites, "skipped": skipped,
                      "comments": comments[:20]}
