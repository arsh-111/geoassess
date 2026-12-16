"""Append-only access to ``audit_event``.

This module deliberately exposes **insert and select only**: there is no code path that changes
or removes an audit row (``tests/backend/test_tarp_escalation.py`` asserts it). The ORM model
also refuses updates / deletes, and on SQLite the migration adds triggers that do the same.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...db.models import AuditEventRow


def insert(session: Session, *, actor: str, action: str, entity_type: str, entity_id: str,
           asset_id: str | None = None, before: dict | None = None, after: dict | None = None,
           note: str = "", at: datetime | None = None) -> AuditEventRow:
    row = AuditEventRow(at=at or datetime.now(UTC), actor=(actor or "system")[:80],
                        action=action, asset_id=asset_id, entity_type=entity_type,
                        entity_id=str(entity_id)[:120], before=before, after=after,
                        note=note or "")
    session.add(row)
    session.flush()
    return row


def select_page(session: Session, asset_id: str, entity_type: str | None = None,
                limit: int = 100, offset: int = 0) -> tuple[list[AuditEventRow], int]:
    """Newest first."""
    where = [AuditEventRow.asset_id == asset_id]
    if entity_type:
        where.append(AuditEventRow.entity_type == entity_type)
    total = session.scalar(select(func.count()).select_from(AuditEventRow).where(*where)) or 0
    rows = session.scalars(select(AuditEventRow).where(*where)
                           .order_by(AuditEventRow.id.desc()).limit(limit).offset(offset))
    return list(rows), int(total)
