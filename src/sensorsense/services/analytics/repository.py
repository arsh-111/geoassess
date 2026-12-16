"""Database access of the analytics service: alert acknowledgements (``alert_ack``).

Everything else the analytics read comes through the sensors service
(``sensors.service.load_asset_data``); asset status is persisted by the assets service.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...db.models import AlertAckRow


def acks(session: Session, asset_id: str) -> dict[str, AlertAckRow]:
    rows = session.scalars(select(AlertAckRow).where(AlertAckRow.asset_id == asset_id))
    return {r.alert_id: r for r in rows}


KEEP = object()


def upsert_ack(session: Session, asset_id: str, alert_id: str, by: str, at: datetime,
               note: str, verdict: str | None | object = KEEP,
               field: tuple[str | None, datetime | None] | object = KEEP) -> AlertAckRow:
    """Insert or update an acknowledgement.

    - ``verdict`` given (a value or an explicit None that clears it): ``verdict_by = by`` and
      ``verdict_at = at``.
    - Not yet acknowledged: the acknowledgement (by, at, note) is taken from the call.
    - Already acknowledged and a verdict or field verification is given: the existing
      acknowledgement (name, time, note) is kept; a non-empty ``note`` is appended to the
      stored note as ``"<by>: <note>"``.
    - Already acknowledged, no verdict and no field verification: re-acknowledgement, (by,
      at, note) are replaced and
      the stored verdict is kept.
    - ``field`` given: ``(field_cause, inspected_at)`` of a field inspection replace the stored
      ones (KEEP leaves them).
    """
    row = session.get(AlertAckRow, (asset_id, alert_id))
    has_verdict = verdict is not KEEP
    if row is None:
        row = AlertAckRow(asset_id=asset_id, alert_id=alert_id, acknowledged_by=by,
                          acknowledged_at=at, note=note)
        session.add(row)
    elif not has_verdict and field is KEEP:
        row.acknowledged_by, row.acknowledged_at, row.note = by, at, note
    elif note.strip():
        line = f"{by}: {note.strip()}"
        row.note = f"{row.note}\n{line}" if (row.note or "").strip() else line
    if has_verdict:
        row.verdict, row.verdict_by, row.verdict_at = verdict, by, at
    if field is not KEEP:
        row.field_cause, row.inspected_at = field
    session.flush()
    return row


def verdicts(session: Session, asset_id: str) -> dict[str, str]:
    """alert_id -> analyst verdict, for the acknowledgements that carry one."""
    rows = session.execute(select(AlertAckRow.alert_id, AlertAckRow.verdict)
                           .where(AlertAckRow.asset_id == asset_id,
                                  AlertAckRow.verdict.is_not(None)))
    return {a: v for a, v in rows}
