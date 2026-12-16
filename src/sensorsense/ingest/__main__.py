"""Import real-world monitoring data as a new asset.

    python -m sensorsense.ingest usgs FILE.rdb --name "Lake X" --type dam [--lon .. --lat ..]
    python -m sensorsense.ingest csv FILE.csv --map channels.json --name "Bridge Y" --type airport
    python -m sensorsense.ingest toa5 CR1000_Table1.dat --map channels.json --into lake-x
    python -m sensorsense.ingest prisms ats_export.csv --map points.json --into metro-1
    python -m sensorsense.ingest rest vendor_api.json --into bridge-y      (FILE = API config)
    add --dry-run to parse and check without writing to the database;
    --into ASSET_ID adds the instruments to an existing asset instead of creating one
    python -m sensorsense.ingest egms EGMS_L3_U.csv --into lake-x --radius 1500 \
        --product "EGMS ortho vertical 2019-2023"   (InSAR points: a layer, not instruments)

The database is the one the server uses (``DATABASE_URL``, default data/sensorsense.db).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import httpx

from ..contracts import schemas as s
from . import formats
from .importer import add_channels, check, import_asset


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m sensorsense.ingest", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("format", choices=[*sorted(formats.FORMATS), "egms"])
    ap.add_argument("file", type=Path)
    ap.add_argument("--map", type=Path, help="channel map JSON (csv format)")
    ap.add_argument("--name", help="name of the new asset")
    ap.add_argument("--type", dest="asset_type", help="asset type of the new asset")
    ap.add_argument("--into", metavar="ASSET_ID", help="add to this existing asset instead")
    ap.add_argument("--lon", type=float)
    ap.add_argument("--lat", type=float)
    ap.add_argument("--zone", default="", help="zone for channels without one")
    ap.add_argument("--source", default="", help="citation stored with the asset")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--radius", type=float, default=1000.0, help="egms: metres around the asset")
    ap.add_argument("--max-points", type=int, default=2000, help="egms: most points kept")
    ap.add_argument("--product", default="", help="egms: product label, e.g. level/component")
    a = ap.parse_args(argv)
    if a.format == "egms":
        if a.into is None:
            ap.error("egms needs --into ASSET_ID (points are placed around an existing asset)")
        return _egms(a)

    if a.into is None and not (a.name and a.asset_type):
        ap.error("give --name and --type for a new asset, or --into ASSET_ID")
    fmt = formats.get(a.format)
    if fmt.needs_map and a.map is None:
        ap.error(f"{fmt.name} needs --map")
    try:
        channel_map = json.loads(a.map.read_text(encoding="utf-8")) if a.map else None
        channels, report = fmt.parse(a.file, channel_map)
        for ch in channels:
            ch.zone = ch.zone or a.zone
        if a.into is None:
            check(a.asset_type, channels)
    except (OSError, ValueError, httpx.HTTPError) as e:  # a message, not a traceback
        print(f"error: {e}", file=sys.stderr)
        return 2
    source = a.source or fmt.default_source(a.file, report)
    for ch in channels:
        print(f"  {ch.code or '(auto)':8} {ch.kind:18} {len(ch.series):7d} readings "
              f"{ch.series.index.min()} .. {ch.series.index.max()}  {'; '.join(ch.notes)}")
    for line in report.get("skipped", []) + report.get("ignored_columns", []):
        print(f"  skipped: {line}")
    if a.dry_run and a.into is None:
        print("dry run: nothing written")
        return 0
    from .. import db
    from ..services.assets import service as assets
    from ..services.common.errors import DomainError

    db.init_db()
    if a.into is not None:
        try:
            if a.dry_run:
                check(assets.get_asset(a.into).type, channels)
                print("dry run: nothing written")
                return 0
            out = add_channels(a.into, channels)
        except (ValueError, DomainError) as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
        print(f"added to {a.into}: " + ", ".join(f"{c} {n}" for c, n in out["sensors"].items()))
        return 0
    loc = None if a.lon is None or a.lat is None else s.GeoPoint(longitude=a.lon, latitude=a.lat)
    out = import_asset(a.name, a.asset_type, channels, location=loc, source_ref=source,
                       description=f"Imported from {a.file.name}")
    print(f"created asset {out['asset_id']}: " +
          ", ".join(f"{c} {n}" for c, n in out["sensors"].items()))
    return 0


def _egms(a) -> int:
    from .. import db
    from ..services.assets import service as assets
    from ..services.common.errors import DomainError
    from ..services.insar import service as insar
    from . import egms

    db.init_db()
    try:
        loc = assets.get_asset(a.into).location
        points, report = egms.read_points(a.file, loc.latitude, loc.longitude, a.radius,
                                          a.max_points)
    except (OSError, ValueError, DomainError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print(f"  {report['points_in_file']} points in the file, {report['within_radius']} within "
          f"{a.radius:.0f} m, keeping {report['kept']}; {report['epochs']} epochs "
          f"{report['first']} .. {report['last']}; velocity from {report['velocity']}")
    if a.dry_run:
        print("dry run: nothing written")
        return 0
    source = a.source or (f"EGMS (Copernicus Land Monitoring Service), file {a.file.name}; "
                          "contains modified Copernicus Sentinel data")
    n = insar.replace_layer(a.into, points, a.product or a.file.stem, source)
    print(f"InSAR layer of {a.into}: {n} points")
    return 0


if __name__ == "__main__":
    sys.exit(main())
