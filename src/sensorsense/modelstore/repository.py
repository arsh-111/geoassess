"""Registry queries (``model_artifact``). Functions take the caller's session."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from ..db.models import ModelArtifactRow as Row

RETAIN_SUPERSEDED = 2          # keep the active artifact + this many older ones per subject


def active(session: Session, asset_id: str, kind: str, subject: str) -> Row | None:
    return session.scalars(sa.select(Row).where(
        Row.asset_id == asset_id, Row.kind == kind, Row.subject == subject,
        Row.status == "active").order_by(Row.version.desc())).first()


def next_version(session: Session, asset_id: str, kind: str, subject: str) -> int:
    v = session.scalar(sa.select(sa.func.max(Row.version)).where(
        Row.asset_id == asset_id, Row.kind == kind, Row.subject == subject))
    return int(v or 0) + 1


def for_asset(session: Session, asset_id: str) -> list[Row]:
    return list(session.scalars(sa.select(Row).where(Row.asset_id == asset_id)))


def active_for_asset(session: Session, asset_id: str,
                     kinds: Iterable[str] | None = None) -> list[Row]:
    q = sa.select(Row).where(Row.asset_id == asset_id, Row.status == "active")
    if kinds is not None:
        q = q.where(Row.kind.in_(list(kinds)))
    return list(session.scalars(q))


def active_token_rows(session: Session, asset_id: str) -> list[tuple[str, str, str, int]]:
    return [tuple(r) for r in session.execute(
        sa.select(Row.kind, Row.subject, Row.id, Row.version).where(
            Row.asset_id == asset_id, Row.status == "active"))]


def supersede_active(session: Session, asset_id: str, kind: str, subject: str) -> None:
    """A new version replaces the active one and any stale ones (those keep their
    stale_reason as history)."""
    session.execute(sa.update(Row).where(
        Row.asset_id == asset_id, Row.kind == kind, Row.subject == subject,
        Row.status.in_(("active", "stale"))).values(status="superseded"))


def pending_retrain(session: Session, asset_id: str, kind: str, subject: str,
                    code: str) -> Row | None:
    """The newest row marked stale for a queued retrain (``stale_reason == code``)."""
    return session.scalars(sa.select(Row).where(
        Row.asset_id == asset_id, Row.kind == kind, Row.subject == subject,
        Row.status == "stale", Row.stale_reason == code).order_by(Row.version.desc())).first()


def stale_with(session: Session, asset_id: str, kinds: Iterable[str], code: str,
               status: str, new_reason: str) -> int:
    """Re-mark rows of ``kinds`` that are stale with ``code``. Returns the count."""
    res = session.execute(sa.update(Row).where(
        Row.asset_id == asset_id, Row.kind.in_(list(kinds)), Row.status == "stale",
        Row.stale_reason == code).values(status=status, stale_reason=new_reason))
    return int(res.rowcount or 0)


def mark_active_stale(session: Session, asset_id: str, kinds: Iterable[str],
                      code: str) -> int:
    res = session.execute(sa.update(Row).where(
        Row.asset_id == asset_id, Row.kind.in_(list(kinds)), Row.status == "active")
        .values(status="stale", stale_reason=code))
    return int(res.rowcount or 0)


def mark(session: Session, artifact_id: str, status: str, reason: str | None) -> None:
    session.execute(sa.update(Row).where(Row.id == artifact_id)
                    .values(status=status, stale_reason=reason))


def mark_where(session: Session, asset_id: str, reason: str,
               subjects: Iterable[str] | None = None,
               subject_prefixes: Iterable[str] = (),
               kinds: Iterable[str] | None = None) -> list[Row]:
    """Mark matching active/superseded rows stale. Returns the rows (with their paths)."""
    q = sa.select(Row).where(Row.asset_id == asset_id,
                             Row.status.in_(("active", "superseded")))
    if kinds is not None:
        q = q.where(Row.kind.in_(list(kinds)))
    conds = []
    if subjects is not None:
        conds.append(Row.subject.in_(list(subjects)))
    for p in subject_prefixes:
        conds.append(Row.subject.like(p.replace("%", r"\%").replace("_", r"\_") + "%",
                                      escape="\\"))
    if conds:
        q = q.where(sa.or_(*conds))
    rows = list(session.scalars(q))
    for r in rows:
        r.status, r.stale_reason = "stale", reason
    return rows


def prune(session: Session, asset_id: str, kind: str, subject: str,
          keep: int = RETAIN_SUPERSEDED) -> list[str]:
    """Delete non-active rows beyond the newest ``keep`` of one subject. Returns their paths."""
    rows = list(session.scalars(sa.select(Row).where(
        Row.asset_id == asset_id, Row.kind == kind, Row.subject == subject,
        Row.status != "active").order_by(Row.version.desc())))
    paths = []
    for r in rows[keep:]:
        if r.path:
            paths.append(r.path)
        session.delete(r)
    return paths


def purge_asset(session: Session, asset_id: str, before: datetime | None = None) -> list[str]:
    """Delete the rows of an asset id (only those trained before ``before`` when given).
    Returns their paths."""
    q = sa.select(Row).where(Row.asset_id == asset_id)
    if before is not None:
        q = q.where(Row.trained_at < before)
    rows = list(session.scalars(q))
    paths = [r.path for r in rows if r.path]
    for r in rows:
        session.delete(r)
    return paths
