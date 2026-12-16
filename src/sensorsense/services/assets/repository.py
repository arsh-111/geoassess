"""Database access for the assets service: asset, bim_model, ground_truth_event, meta."""

from __future__ import annotations

from sqlalchemy import delete as sa_delete
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from ...db.models import (
    Asset,
    BimModelRow,
    ExternalModelRow,
    GroundTruthEventRow,
    Meta,
    utcnow,
)


def get(session: Session, asset_id: str) -> Asset | None:
    return session.get(Asset, asset_id)


def list_assets(session: Session, asset_type: str | None = None,
                q: str | None = None, org: str | None = None) -> list[Asset]:
    stmt = select(Asset).order_by(Asset.created_at, Asset.id)
    if org is not None:
        stmt = stmt.where(Asset.org_id == org)
    if asset_type:
        stmt = stmt.where(Asset.type == asset_type)
    if q:
        like = f"%{q.lower()}%"
        stmt = stmt.where(func.lower(Asset.name).like(like) | func.lower(Asset.description)
                          .like(like) | Asset.id.like(like))
    return list(session.scalars(stmt))


def ids(session: Session) -> set[str]:
    return set(session.scalars(select(Asset.id)))


def name_taken(session: Session, name: str, exclude: str | None = None,
               org: str | None = None) -> bool:
    stmt = select(Asset.id).where(func.lower(Asset.name) == name.strip().lower())
    if org is not None:                # names are unique per organisation
        stmt = stmt.where(Asset.org_id == org)
    if exclude:
        stmt = stmt.where(Asset.id != exclude)
    return session.scalars(stmt).first() is not None


def add(session: Session, asset: Asset) -> Asset:
    session.add(asset)
    session.flush()
    return asset


def delete(session: Session, asset: Asset) -> None:
    session.delete(asset)
    session.flush()


def bump_version(session: Session, asset_id: str) -> None:
    session.execute(update(Asset).where(Asset.id == asset_id)
                    .values(data_version=Asset.data_version + 1, updated_at=utcnow()))


def version(session: Session, asset_id: str) -> int | None:
    return session.scalars(select(Asset.data_version).where(Asset.id == asset_id)).first()


def save_status(session: Session, asset_id: str, version: int, status: dict) -> None:
    session.execute(update(Asset).where(Asset.id == asset_id, Asset.data_version == version)
                    .values(status_cache=status, status_version=version))


# --------------------------------------------------------------------------- BIM + events
def get_model(session: Session, asset_id: str) -> dict | None:
    row = session.get(BimModelRow, asset_id)
    return None if row is None else row.model


def set_model(session: Session, asset_id: str, model: dict) -> None:
    row = session.get(BimModelRow, asset_id)
    if row is None:
        session.add(BimModelRow(asset_id=asset_id, model=model))
    else:
        row.model = model
    session.flush()


def add_events(session: Session, rows: list[GroundTruthEventRow]) -> None:
    session.add_all(rows)
    session.flush()


def events(session: Session, asset_id: str) -> list[GroundTruthEventRow]:
    return list(session.scalars(select(GroundTruthEventRow)
                                .where(GroundTruthEventRow.asset_id == asset_id)))


# --------------------------------------------------------------------------- external models
def external_models(session: Session, asset_id: str) -> list[ExternalModelRow]:
    return list(session.scalars(select(ExternalModelRow)
                                .where(ExternalModelRow.asset_id == asset_id)
                                .order_by(ExternalModelRow.created_at, ExternalModelRow.id)))


def get_external_model(session: Session, asset_id: str,
                       model_id: str) -> ExternalModelRow | None:
    row = session.get(ExternalModelRow, model_id)
    return row if row is not None and row.asset_id == asset_id else None


def count_external_models(session: Session, asset_id: str) -> int:
    return int(session.scalar(select(func.count()).select_from(ExternalModelRow)
                              .where(ExternalModelRow.asset_id == asset_id)) or 0)


def add_external_model(session: Session, row: ExternalModelRow) -> ExternalModelRow:
    session.add(row)
    session.flush()
    return row


def delete_external_model(session: Session, row: ExternalModelRow) -> None:
    session.delete(row)
    session.flush()


# --------------------------------------------------------------------------- meta
def get_meta(session: Session, key: str) -> str | None:
    row = session.get(Meta, key)
    return None if row is None else row.value


def set_meta(session: Session, key: str, value: str) -> None:
    row = session.get(Meta, key)
    if row is None:
        session.add(Meta(key=key, value=value))
    else:
        row.value = value
    session.flush()


def delete_meta_prefix(session: Session, prefix: str) -> None:
    session.execute(sa_delete(Meta).where(Meta.key.startswith(prefix, autoescape=True)))
