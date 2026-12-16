"""Campbell Scientific TOA5 data files (LoggerNet / CardConvert ASCII table output).

Layout (Campbell Scientific LoggerNet manual, "TOA5"): four header lines, then CSV data.

1. file environment: "TOA5", station name, logger model, serial number, OS version, program
   name, program signature, table name;
2. field names (optional ``TIMESTAMP`` and ``RECORD`` first);
3. units (``TS`` / ``RN`` placeholders for the timestamp and record number);
4. processing (``Smp``, ``Avg``, ``Max`` ...).

Missing values are written as ``NAN``. Timestamps are the logger clock, which has no time zone:
give it with the channel map's ``timezone`` (default UTC). Columns are mapped to instruments
with the same JSON channel map as ``wide_csv`` (column name -> kind, code, scale ...).
"""

from __future__ import annotations

import csv
import io
from pathlib import Path

import pandas as pd

from .channels import Channel
from .wide_csv import map_frame

ENV_FIELDS = ("format", "station", "logger_model", "serial", "os_version", "program",
              "program_signature", "table")


def read_toa5(text: str) -> tuple[pd.DataFrame, dict]:
    """Parse TOA5 text into a frame (numeric columns, ``TIMESTAMP`` as string) and the header
    metadata ``{station, logger_model, ..., table, units: {field: unit}, processing: {...}}``."""
    rows = list(csv.reader(io.StringIO(text)))
    if len(rows) < 4 or not rows[0] or rows[0][0] != "TOA5":
        raise ValueError("not a TOA5 file: the first line must start with \"TOA5\"")
    fields, units, proc = rows[1], rows[2], rows[3]
    if not (len(fields) == len(units) == len(proc)):
        raise ValueError("TOA5 header lines 2-4 (names, units, processing) differ in length")
    if len(set(fields)) != len(fields):
        raise ValueError("TOA5 field names are not unique")
    data = [r for r in rows[4:] if r]
    if not data:
        raise ValueError("TOA5 file has no data rows")
    bad = [i + 5 for i, r in enumerate(data) if len(r) != len(fields)]
    if bad:
        raise ValueError(f"TOA5 data row(s) with a wrong number of fields at line(s) {bad[:5]}")
    frame = pd.DataFrame(data, columns=fields)
    for c in fields:
        if c != "TIMESTAMP":
            frame[c] = pd.to_numeric(frame[c].replace({"NAN": None, "INF": None,
                                                         "-INF": None}), errors="coerce")
    meta = dict(zip(ENV_FIELDS, rows[0], strict=False))
    meta["units"] = dict(zip(fields, units, strict=True))
    meta["processing"] = dict(zip(fields, proc, strict=True))
    return frame, meta


def parse(path: Path, channel_map: dict) -> tuple[list[Channel], dict]:
    frame, meta = read_toa5(Path(path).read_text(encoding="utf-8-sig"))
    if "TIMESTAMP" not in frame:
        raise ValueError("TOA5 table has no TIMESTAMP field; it cannot be imported")
    channels, report = map_frame(frame, channel_map, Path(path).name, ts_col="TIMESTAMP")
    for ch, col in zip(channels, channel_map["channels"], strict=True):
        unit, how = meta["units"].get(col, ""), meta["processing"].get(col, "")
        ch.notes.append(f"logger unit '{unit}', processing '{how}'")
    report["ignored_columns"] = [c for c in report["ignored_columns"] if c != "RECORD"]
    report["logger"] = {k: meta.get(k, "") for k in ENV_FIELDS[1:]}
    return channels, report
