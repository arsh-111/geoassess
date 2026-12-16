"""Audit log use cases: record an event (from any service) and list an asset's events.

``record`` takes the caller's session so the audit row commits atomically with the change it
describes. The actor comes from the request body where the contract has one (e.g.
``acknowledged_by``, ``EscalationUpdate.actor``), otherwise "system" (auth arrives in Phase 7).
"""

from __future__ import annotations

from datetime import UTC, datetime

import numpy as np
import pandas as pd
from sqlalchemy.orm import Session

from ...contracts import schemas as s
from ...db import session_scope
from ..assets import service as assets
from ..common import auth
from ..common.errors import Invalid
from . import repository as repo

SYSTEM = "system"
MAX_LIMIT = 1000


def plain(obj):
    """JSON-safe copy (datetimes -> ISO, numpy -> python, NaN -> None)."""
    if isinstance(obj, dict):
        return {str(k): plain(v) for k, v in obj.items()}
    if isinstance(obj, list | tuple):
        return [plain(v) for v in obj]
    if isinstance(obj, pd.Timestamp | datetime):
        t = pd.Timestamp(obj)
        t = t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")
        return t.isoformat()
    if isinstance(obj, np.bool_):
        return bool(obj)
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, float | np.floating):
        return float(obj) if np.isfinite(obj) else None
    return obj


def record(session: Session, *, action: str, entity_type: str, entity_id: str,
           asset_id: str | None, actor: str | None = None, before=None, after=None,
           note: str = "") -> None:
    signed_in = auth.current()
    if signed_in is not None:          # with sign-on the token's identity is the actor
        actor = signed_in.name
    repo.insert(session, actor=(actor or "").strip() or SYSTEM, action=action,
                entity_type=entity_type, entity_id=entity_id, asset_id=asset_id,
                before=plain(before) if before is not None else None,
                after=plain(after) if after is not None else None, note=note)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def list_events(asset_id: str, limit: int = 100, offset: int = 0,
                entity_type: str | None = None) -> s.AuditPage:
    if not 1 <= int(limit) <= MAX_LIMIT:
        raise Invalid(f"limit must be between 1 and {MAX_LIMIT}")
    if int(offset) < 0:
        raise Invalid("offset must not be negative")
    with session_scope() as session:
        assets.get_or_404(session, asset_id)
        rows, total = repo.select_page(session, asset_id, (entity_type or "").strip() or None,
                                       int(limit), int(offset))
        items = [s.AuditEvent(id=r.id, at=_aware(r.at), actor=r.actor, action=r.action,
                              entity_type=r.entity_type, entity_id=r.entity_id,
                              before=r.before, after=r.after, note=r.note or "")
                 for r in rows]
    return s.AuditPage(items=items, total=total)
