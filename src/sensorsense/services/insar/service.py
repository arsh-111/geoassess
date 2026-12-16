"""InSAR layer use cases: replace the layer from an import, list, one point with the nearest
instruments, delete."""

from __future__ import annotations

import math
from datetime import date

from sqlalchemy import delete, select

from ...contracts import schemas as s
from ...db import session_scope
from ...db.models import InsarPointRow, Sensor
from ..assets import service as assets
from ..audit import service as audit
from ..common.errors import NotFound

NEAREST = 5


def _point(r: InsarPointRow) -> s.InsarPoint:
    d = r.series["dates"]
    return s.InsarPoint(pid=r.pid, position=s.LocalPosition(east=r.east, north=r.north, up=0.0),
                        latitude=r.latitude, longitude=r.longitude,
                        mean_velocity=round(r.mean_velocity, 3), velocity_std=r.velocity_std,
                        coherence=r.coherence, n_epochs=len(d), first=date.fromisoformat(d[0]),
                        last=date.fromisoformat(d[-1]))


def replace_layer(asset_id: str, points: list[dict], product: str, source_ref: str,
                  actor: str = "import") -> int:
    """Replace the asset's InSAR layer with ``points`` (``ingest.egms.read_points`` output) in
    one transaction. Returns the number of points stored."""
    with session_scope() as session:
        assets.get_or_404(session, asset_id)
        old = session.scalar(select(InsarPointRow.id).where(InsarPointRow.asset_id == asset_id)
                             .limit(1))
        session.execute(delete(InsarPointRow).where(InsarPointRow.asset_id == asset_id))
        for p in points:
            session.add(InsarPointRow(
                asset_id=asset_id, pid=p["pid"], latitude=p["latitude"],
                longitude=p["longitude"], east=p["east"], north=p["north"], height=p["height"],
                mean_velocity=p["mean_velocity"], velocity_std=p["velocity_std"],
                coherence=p["coherence"], product=product[:80], source_ref=source_ref[:2000],
                series={"dates": p["dates"], "values": p["values"]}))
        audit.record(session, action="insar.import", entity_type="asset", entity_id=asset_id,
                     asset_id=asset_id, actor=actor, before={"replaced": old is not None},
                     after={"points": len(points), "product": product}, note=source_ref[:200])
    return len(points)


def _rows(session, asset_id: str) -> list[InsarPointRow]:
    assets.get_or_404(session, asset_id)
    return list(session.scalars(select(InsarPointRow).where(InsarPointRow.asset_id == asset_id)
                                .order_by(InsarPointRow.pid)))


def get_layer(asset_id: str) -> s.InsarLayer:
    with session_scope() as session:
        rows = _rows(session, asset_id)
        first = rows[0] if rows else None
        return s.InsarLayer(asset_id=asset_id, product=first.product if first else "",
                            source_ref=first.source_ref if first else "",
                            imported_at=first.imported_at if first else None,
                            points=[_point(r) for r in rows])


def get_point(asset_id: str, pid: str) -> s.InsarPointDetail:
    with session_scope() as session:
        assets.get_or_404(session, asset_id)
        r = session.scalar(select(InsarPointRow).where(InsarPointRow.asset_id == asset_id,
                                                       InsarPointRow.pid == pid))
        if r is None:
            raise NotFound(f"InSAR point '{pid}' not found on asset '{asset_id}'")
        sensors = session.scalars(select(Sensor).where(Sensor.asset_id == asset_id)).all()
        near = sorted((math.hypot(x.east - r.east, x.north - r.north), x.code, x.kind)
                      for x in sensors)[:NEAREST]
        return s.InsarPointDetail(
            point=_point(r), product=r.product,
            series=[s.InsarEpoch(date=date.fromisoformat(d), value=v)
                    for d, v in zip(r.series["dates"], r.series["values"], strict=True)],
            nearest_instruments=[s.NearbyInstrument(code=c, kind=k, distance_m=round(d, 1))
                                 for d, c, k in near])


def delete_layer(asset_id: str, actor: str = "api") -> None:
    with session_scope() as session:
        assets.get_or_404(session, asset_id)
        n = session.execute(delete(InsarPointRow).where(InsarPointRow.asset_id == asset_id))
        audit.record(session, action="insar.delete", entity_type="asset", entity_id=asset_id,
                     asset_id=asset_id, actor=actor, before={"points": n.rowcount},
                     after=None, note="")
