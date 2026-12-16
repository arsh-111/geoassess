"""Field workflow use cases.

Reading flags: a flagged reading stays in ``reading`` untouched; ``sensors.load_asset_data``
drops flagged timestamps, so every analysis recomputes without them (the asset's data version
is bumped). Flag and unflag are audited with who and why.

Photos: only JPEG, PNG and WebP, recognised by their first bytes (the declared content type
is not trusted), at most ``SENSORSENSE_PHOTO_MAX_MB`` (default 10) MB, stored as
``photos_dir()/<photo id>.<ext>`` - the name never comes from the upload.
"""

from __future__ import annotations

import os
import secrets
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select

from ...contracts import schemas as s
from ...db import session_scope
from ...db.models import InspectionPhotoRow, InspectionRow, Reading, ReadingFlagRow, Sensor
from ..assets import repository as assets_repo
from ..assets import service as assets
from ..audit import service as audit
from ..common.errors import DomainError, Invalid, NotFound

ROOT = Path(__file__).resolve().parents[4]
CONDITIONS = ("ok", "concern", "urgent")
IMAGE_TYPES = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}


class TooLarge(DomainError):
    status = 413
    title = "Payload Too Large"


class Unsupported(DomainError):
    status = 415
    title = "Unsupported Media Type"


def photos_dir() -> Path:
    return Path(os.getenv("SENSORSENSE_PHOTOS_DIR", str(ROOT / "data" / "inspection_photos")))


def max_photo_bytes() -> int:
    return int(float(os.getenv("SENSORSENSE_PHOTO_MAX_MB", "10")) * 1024 * 1024)


def _aware(dt: datetime | None) -> datetime | None:
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=UTC)


def _epoch(dt: datetime) -> int:
    return int(_aware(dt).timestamp())


def _sensor(session, asset_id: str, code: str) -> Sensor:
    from ..sensors import repository as sensors_repo

    assets.get_or_404(session, asset_id)
    row = sensors_repo.get(session, asset_id, str(code).strip().upper())
    if row is None:
        raise NotFound(f"sensor '{code}' not found on asset '{asset_id}'")
    return row


# --------------------------------------------------------------------------- reading flags
def flagged_ts(session, sensor_ids: list[int]) -> dict[int, set[int]]:
    out: dict[int, set[int]] = {}
    if sensor_ids:
        for sid, ts in session.execute(select(ReadingFlagRow.sensor_id, ReadingFlagRow.ts)
                                       .where(ReadingFlagRow.sensor_id.in_(sensor_ids))):
            out.setdefault(sid, set()).add(int(ts))
    return out


def list_flags(asset_id: str, code: str) -> list[s.ReadingFlag]:
    with session_scope() as session:
        sensor = _sensor(session, asset_id, code)
        rows = session.scalars(select(ReadingFlagRow).where(ReadingFlagRow.sensor_id == sensor.id)
                               .order_by(ReadingFlagRow.ts))
        return [s.ReadingFlag(timestamp=datetime.fromtimestamp(r.ts, UTC), reason=r.reason,
                              flagged_by=r.flagged_by, flagged_at=_aware(r.flagged_at))
                for r in rows]


def set_flags(asset_id: str, code: str, body: s.ReadingFlagRequest, flag: bool
              ) -> s.ReadingFlagResult:
    wanted = {_epoch(t): t for t in body.timestamps}
    with session_scope() as session:
        sensor = _sensor(session, asset_id, code)
        present = set(session.scalars(select(Reading.ts).where(
            Reading.sensor_id == sensor.id, Reading.ts.in_(list(wanted)))))
        already = flagged_ts(session, [sensor.id]).get(sensor.id, set())
        unknown = sorted(wanted[t] for t in wanted if t not in present)
        if flag:
            todo = sorted(present - already)
            for t in todo:
                session.add(ReadingFlagRow(sensor_id=sensor.id, ts=t, reason=body.reason,
                                           flagged_by=body.by, flagged_at=datetime.now(UTC)))
        else:
            todo = sorted(present & already)
            for t in todo:
                session.delete(session.get(ReadingFlagRow, (sensor.id, t)))
        if todo:
            assets_repo.bump_version(session, asset_id)     # analytics recompute
            audit.record(session, action="reading.flag" if flag else "reading.unflag",
                         entity_type="sensor", entity_id=sensor.code, asset_id=asset_id,
                         actor=body.by, note=body.reason,
                         after={"timestamps": [datetime.fromtimestamp(t, UTC).isoformat()
                                               for t in todo]})
    if todo:
        from ..sensors import service as sensors

        sensors.forget(asset_id)
    return s.ReadingFlagResult(changed=len(todo), unknown=unknown)


# --------------------------------------------------------------------------- inspections
def _photo(r: InspectionPhotoRow) -> s.InspectionPhoto:
    return s.InspectionPhoto(id=r.id, content_type=r.content_type, size_bytes=r.size_bytes,
                             created_at=_aware(r.created_at))


def _inspection(r: InspectionRow, photos: list[InspectionPhotoRow]) -> s.Inspection:
    return s.Inspection(id=r.id, asset_id=r.asset_id, sensor_code=r.sensor_code, zone=r.zone,
                        condition=r.condition, note=r.note, inspector=r.inspector,
                        observed_at=_aware(r.observed_at), created_at=_aware(r.created_at),
                        photos=[_photo(p) for p in photos])


def list_inspections(asset_id: str) -> list[s.Inspection]:
    with session_scope() as session:
        assets.get_or_404(session, asset_id)
        rows = list(session.scalars(select(InspectionRow).where(
            InspectionRow.asset_id == asset_id).order_by(InspectionRow.observed_at.desc())
            .limit(500)))
        photos: dict[str, list] = {}
        for p in session.scalars(select(InspectionPhotoRow).where(
                InspectionPhotoRow.inspection_id.in_([r.id for r in rows]))
                .order_by(InspectionPhotoRow.created_at)):
            photos.setdefault(p.inspection_id, []).append(p)
        return [_inspection(r, photos.get(r.id, [])) for r in rows]


def create_inspection(asset_id: str, body: s.InspectionCreate) -> s.Inspection:
    now = datetime.now(UTC)
    with session_scope() as session:
        assets.get_or_404(session, asset_id)
        code = body.sensor_code.strip().upper() if body.sensor_code else None
        if code:
            _sensor(session, asset_id, code)
        observed = _aware(body.observed_at) or now
        if observed > now:
            raise Invalid("observed_at is in the future")
        row = InspectionRow(id=f"in-{secrets.token_hex(8)}", asset_id=asset_id,
                            sensor_code=code, zone=(body.zone or "").strip() or None,
                            condition=body.condition, note=body.note.strip(),
                            inspector=body.inspector.strip(), observed_at=observed,
                            created_at=now)
        session.add(row)
        session.flush()
        out = _inspection(row, [])
        audit.record(session, action="inspection.create", entity_type="inspection",
                     entity_id=row.id, asset_id=asset_id, actor=row.inspector,
                     after=out.model_dump(mode="json"))
        return out


def _sniff(head: bytes) -> str | None:
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    return None


def add_photo(asset_id: str, inspection_id: str, data: bytes) -> s.InspectionPhoto:
    if len(data) > max_photo_bytes():
        raise TooLarge(f"photo larger than {max_photo_bytes() // (1024 * 1024)} MB")
    ctype = _sniff(data[:16])
    if ctype is None:
        raise Unsupported("only JPEG, PNG and WebP photos are accepted")
    with session_scope() as session:
        ins = session.get(InspectionRow, inspection_id)
        if ins is None or ins.asset_id != asset_id:
            raise NotFound(f"inspection '{inspection_id}' not found on asset '{asset_id}'")
        pid = f"ph-{secrets.token_hex(8)}"
        folder = photos_dir()
        folder.mkdir(parents=True, exist_ok=True)
        tmp = folder / f"{pid}.part"
        tmp.write_bytes(data)
        tmp.replace(folder / f"{pid}{IMAGE_TYPES[ctype]}")
        row = InspectionPhotoRow(id=pid, inspection_id=inspection_id, content_type=ctype,
                                 size_bytes=len(data), created_at=datetime.now(UTC))
        session.add(row)
        session.flush()
        audit.record(session, action="inspection.photo", entity_type="inspection",
                     entity_id=inspection_id, asset_id=asset_id, actor=ins.inspector,
                     after={"photo": pid, "bytes": len(data), "type": ctype})
        return _photo(row)


def photo_file(asset_id: str, inspection_id: str, photo_id: str) -> tuple[Path, str]:
    with session_scope() as session:
        ins = session.get(InspectionRow, inspection_id)
        row = session.get(InspectionPhotoRow, photo_id)
        if (ins is None or ins.asset_id != asset_id or row is None
                or row.inspection_id != inspection_id):
            raise NotFound(f"photo '{photo_id}' not found")
        ctype = row.content_type
    path = photos_dir() / f"{photo_id}{IMAGE_TYPES[ctype]}"
    if not path.is_file():
        raise NotFound(f"the file of photo '{photo_id}' is no longer available")
    return path, ctype
