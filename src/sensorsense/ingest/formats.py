"""Registry of import formats. A new format is one ``Format`` entry: a parser that turns a file
(plus an optional channel map) into ``Channel`` objects and a report, and the citation stored
with the asset when the user gives none."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import usgs, wide_csv
from .channels import Channel

Parsed = tuple[list[Channel], dict]


@dataclass(frozen=True)
class Format:
    name: str
    description: str
    parse: Callable[[Path, dict | None], Parsed]
    default_source: Callable[[Path, dict], str]
    needs_map: bool = False


def _usgs(path: Path, _map: dict | None) -> Parsed:
    return usgs.parse(path.read_text(encoding="utf-8"))


def _csv(path: Path, channel_map: dict | None) -> Parsed:
    if channel_map is None:
        raise ValueError("the csv format needs a channel map (--map)")
    return wide_csv.parse(path, channel_map)


FORMATS: dict[str, Format] = {f.name: f for f in (
    Format("usgs", "USGS NWIS instantaneous or daily values, RDB format", _usgs,
           lambda p, r: (f"USGS Water Services, site {r['site']}, file {p.name}; "
                         "provisional data are subject to revision")),
    Format("csv", "wide CSV, one column per channel, with a JSON channel map", _csv,
           lambda p, r: r.get("source") or f"CSV import {p.name}", needs_map=True),
)}


def get(name: str) -> Format:
    try:
        return FORMATS[name]
    except KeyError:
        raise ValueError(f"unknown format {name!r}; known: {', '.join(sorted(FORMATS))}") \
            from None
