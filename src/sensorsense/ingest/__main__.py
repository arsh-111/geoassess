"""Import real-world monitoring data as a new asset.

    python -m sensorsense.ingest usgs FILE.rdb --name "Lake X" --type dam [--lon .. --lat ..]
    python -m sensorsense.ingest csv FILE.csv --map channels.json --name "Bridge Y" --type airport
    add --dry-run to parse and check without writing to the database

The database is the one the server uses (``DATABASE_URL``, default data/sensorsense.db).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ..contracts import schemas as s
from . import usgs, wide_csv
from .importer import check, import_asset


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m sensorsense.ingest", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("format", choices=["usgs", "csv"])
    ap.add_argument("file", type=Path)
    ap.add_argument("--map", type=Path, help="channel map JSON (csv format)")
    ap.add_argument("--name", required=True)
    ap.add_argument("--type", required=True, dest="asset_type")
    ap.add_argument("--lon", type=float)
    ap.add_argument("--lat", type=float)
    ap.add_argument("--zone", default="", help="zone for channels without one")
    ap.add_argument("--source", default="", help="citation stored with the asset")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)

    if a.format == "usgs":
        channels, report = usgs.parse(a.file.read_text(encoding="utf-8"))
        source = a.source or (f"USGS Water Services, site {report['site']}, file {a.file.name}; "
                              "provisional data are subject to revision")
    else:
        if a.map is None:
            ap.error("csv needs --map")
        channels, report = wide_csv.parse(a.file, json.loads(a.map.read_text(encoding="utf-8")))
        source = a.source or report.get("source") or f"CSV import {a.file.name}"
    for ch in channels:
        ch.zone = ch.zone or a.zone
    check(a.asset_type, channels)
    for ch in channels:
        print(f"  {ch.code or '(auto)':8} {ch.kind:18} {len(ch.series):7d} readings "
              f"{ch.series.index.min()} .. {ch.series.index.max()}  {'; '.join(ch.notes)}")
    for line in report.get("skipped", []) + report.get("ignored_columns", []):
        print(f"  skipped: {line}")
    if a.dry_run:
        print("dry run: nothing written")
        return 0
    from .. import db

    db.init_db()
    loc = None if a.lon is None or a.lat is None else s.GeoPoint(longitude=a.lon, latitude=a.lat)
    out = import_asset(a.name, a.asset_type, channels, location=loc, source_ref=source,
                       description=f"Imported from {a.file.name}")
    print(f"created asset {out['asset_id']}: " +
          ", ".join(f"{c} {n}" for c, n in out["sensors"].items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
