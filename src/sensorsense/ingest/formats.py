"""Registry of import formats. A new format is one ``Format`` entry: a parser that turns a file
(plus an optional channel map) into ``Channel`` objects and a report, and the citation stored
with the asset when the user gives none."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import prisms, rest_json, toa5, usgs, wide_csv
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


def _need(channel_map: dict | None, fmt: str) -> dict:
    if channel_map is None:
        raise ValueError(f"the {fmt} format needs a map (--map)")
    return channel_map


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
    Format("toa5", "Campbell Scientific TOA5 logger table, with a JSON channel map",
           lambda p, m: toa5.parse(p, _need(m, "toa5")),
           lambda p, r: r.get("source") or f"Campbell TOA5 {r['logger'].get('station', '')} "
                                            f"table {r['logger'].get('table', '')}, file {p.name}",
           needs_map=True),
    Format("prisms", "automated total station prism export (long table) with a JSON point map",
           lambda p, m: prisms.parse(p, _need(m, "prisms")),
           lambda p, r: r.get("source") or f"total station export {p.name}", needs_map=True),
    Format("rest", "monitoring platform REST API (JSON); FILE is the mapping config",
           lambda p, _m: rest_json.parse(p), lambda p, r: r["source"]),
)}


def get(name: str) -> Format:
    try:
        return FORMATS[name]
    except KeyError:
        raise ValueError(f"unknown format {name!r}; known: {', '.join(sorted(FORMATS))}") \
            from None
