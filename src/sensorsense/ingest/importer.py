"""Create an asset from ingested channels through the same services the API uses.

All-or-nothing: the channels are checked against the asset type before anything is written, and
the new asset is deleted again if any instrument or reading upload fails.
"""

from __future__ import annotations

import logging

from ..contracts import schemas as s
from ..contracts.catalog import ASSET_TYPE_INFO, ASSET_TYPES, SENSOR_KINDS
from ..db import session_scope
from ..services.assets import repository as asset_repo
from ..services.assets import service as assets
from ..services.sensors import service as sensors
from .channels import Channel
from .writer import ingest_frame

log = logging.getLogger("sensorsense.ingest")
_DRIVER_OF_KIND = {"rain_gauge": "rainfall", "water_level": "water_level",
                   "air_temperature": "temperature", "excavation_progress": "excavation",
                   "traffic_load": "traffic", "barometer": "barometric_pressure"}


def check(asset_type: str, channels: list[Channel]) -> None:
    """Raise ValueError when the channels cannot form an asset of ``asset_type``."""
    if asset_type not in ASSET_TYPES:
        raise ValueError(f"asset type must be one of {', '.join(ASSET_TYPES)}")
    if not channels:
        raise ValueError("nothing to import")
    allowed = set(ASSET_TYPE_INFO[asset_type]["drivers"]) | {"barometric_pressure"}
    drivers = [c for c in channels if SENSOR_KINDS[c.kind]["role"] == "driver"]
    for c in drivers:
        d = _DRIVER_OF_KIND.get(c.kind)
        if d not in allowed:
            raise ValueError(f"a {asset_type} asset does not use the {d} driver ({c.kind}); "
                             f"choose another asset type or leave that channel out")
    kinds = [c.kind for c in drivers]
    dup = sorted({k for k in kinds if kinds.count(k) > 1})
    if dup:
        raise ValueError(f"more than one channel of driver kind(s) {dup}")
    codes = [c.code for c in channels if c.code]
    if len(codes) != len(set(codes)):
        raise ValueError("channel codes must be unique")
    if not any(SENSOR_KINDS[c.kind]["role"] == "response" for c in channels):
        log.warning("no response instrument among the channels: only driver data imported")


def import_asset(name: str, asset_type: str, channels: list[Channel], *,
                 location: s.GeoPoint | None = None, description: str = "",
                 source_ref: str = "") -> dict:
    """Create the asset, its instruments (drivers first) and their readings.
    Returns ``{asset_id, sensors: {code: readings}}``."""
    check(asset_type, channels)
    aid = assets.create_asset(s.AssetCreate(name=name, type=asset_type, location=location,
                                            description=description[:500],
                                            with_demo_data=False), detail=False)
    try:
        with session_scope() as session:
            row = asset_repo.get(session, aid)
            row.data_origin, row.source_ref = "external", source_ref[:2000]
        ordered = sorted(channels, key=lambda c: SENSOR_KINDS[c.kind]["role"] != "driver")
        counts: dict[str, int] = {}
        for i, ch in enumerate(ordered):
            east, north, up = ch.position or (10.0 * i, 0.0, 0.0)   # spread unplaced ones
            sensor = sensors.create_sensor(aid, s.SensorCreate(
                code=ch.code, kind=ch.kind, description=ch.description[:200],
                position=s.LocalPosition(east=east, north=north, up=up), zone=ch.zone[:40],
                data_source="manual"))
            frame = ch.series.rename("value").rename_axis("timestamp").reset_index()
            counts[sensor.code] = ingest_frame(aid, sensor.code, frame)
    except Exception:
        log.exception("import of %s failed; removing the partial asset %s", name, aid)
        assets.delete_asset(aid)
        raise
    return {"asset_id": aid, "sensors": counts}
