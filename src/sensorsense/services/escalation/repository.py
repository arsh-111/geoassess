"""Database access for envelopes, TARP plans, escalations and the notification log."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...db.models import (
    DesignEnvelopeRow,
    EscalationHistoryRow,
    EscalationRow,
    Meta,
    NotificationLogRow,
    Sensor,
    TarpPlanRow,
)


# --------------------------------------------------------------------------- envelopes
def envelope(session: Session, sensor_id: int) -> DesignEnvelopeRow | None:
    return session.scalar(select(DesignEnvelopeRow)
                          .where(DesignEnvelopeRow.sensor_id == sensor_id))


def save_envelope(session: Session, row: DesignEnvelopeRow) -> DesignEnvelopeRow:
    session.add(row)
    session.flush()
    return row


def delete_envelope(session: Session, row: DesignEnvelopeRow) -> None:
    session.delete(row)
    session.flush()


# --------------------------------------------------------------------------- plans
def current_plan(session: Session, sensor_id: int) -> TarpPlanRow | None:
    return session.scalar(select(TarpPlanRow).where(TarpPlanRow.sensor_id == sensor_id)
                          .order_by(TarpPlanRow.version.desc()).limit(1))


def add_plan(session: Session, row: TarpPlanRow) -> TarpPlanRow:
    session.add(row)
    session.flush()
    return row


def sensors_with_plans(session: Session, asset_id: str) -> list[Sensor]:
    sub = select(TarpPlanRow.sensor_id).distinct()
    return list(session.scalars(select(Sensor).where(Sensor.asset_id == asset_id,
                                                     Sensor.id.in_(sub))
                                .order_by(Sensor.code)))


def design_stamp(session: Session, sensor_id: int) -> tuple:
    """Cache key part: (plan version, envelope id + import time)."""
    plan = session.scalar(select(func.max(TarpPlanRow.version))
                          .where(TarpPlanRow.sensor_id == sensor_id))
    env = envelope(session, sensor_id)
    return (plan, None if env is None else (env.id, env.imported_at.isoformat()))


# --------------------------------------------------------------------------- escalations
def escalations(session: Session, asset_id: str, status: str | None = None,
                include_historical: bool = True) -> list[EscalationRow]:
    q = select(EscalationRow).where(EscalationRow.asset_id == asset_id)
    if status:
        q = q.where(EscalationRow.status == status)
    if not include_historical:
        q = q.where(EscalationRow.historical.is_(False))
    return list(session.scalars(q.order_by(EscalationRow.triggered_at.desc(),
                                           EscalationRow.id)))


def get_escalation(session: Session, escalation_id: str) -> EscalationRow | None:
    return session.get(EscalationRow, escalation_id)


def find_escalation(session: Session, asset_id: str, code: str, level: str,
                    triggered_at: datetime) -> EscalationRow | None:
    return session.scalar(select(EscalationRow).where(
        EscalationRow.asset_id == asset_id, EscalationRow.sensor_code == code,
        EscalationRow.level == level, EscalationRow.triggered_at == triggered_at))


def add_escalation(session: Session, row: EscalationRow) -> EscalationRow:
    session.add(row)
    session.flush()
    return row


def due_escalations(session: Session, now: datetime) -> list[EscalationRow]:
    """Live (non-historical) open / acknowledged / escalated escalations past their deadline."""
    return list(session.scalars(select(EscalationRow).where(
        EscalationRow.historical.is_(False),
        EscalationRow.status.in_(("open", "acknowledged", "escalated")),
        EscalationRow.deadline.is_not(None), EscalationRow.deadline <= now)
        .order_by(EscalationRow.deadline)))


def history(session: Session, escalation_ids: list[str]) -> dict[str, list[EscalationHistoryRow]]:
    out: dict[str, list[EscalationHistoryRow]] = {i: [] for i in escalation_ids}
    if not escalation_ids:
        return out
    for h in session.scalars(select(EscalationHistoryRow)
                             .where(EscalationHistoryRow.escalation_id.in_(escalation_ids))
                             .order_by(EscalationHistoryRow.at, EscalationHistoryRow.id)):
        out[h.escalation_id].append(h)
    return out


def add_history(session: Session, escalation_id: str, at: datetime, actor: str, kind: str,
                text: str = "") -> EscalationHistoryRow:
    row = EscalationHistoryRow(escalation_id=escalation_id, at=at, actor=actor[:80], kind=kind,
                               text=text)
    session.add(row)
    session.flush()
    return row


# --------------------------------------------------------------------------- notification log
def log_notification(session: Session, *, asset_id: str | None, escalation_id: str | None,
                     event: str, notifier: str, ok: bool, attempts: int, detail: str) -> None:
    session.add(NotificationLogRow(at=datetime.now(UTC), asset_id=asset_id,
                                   escalation_id=escalation_id, event=event, notifier=notifier,
                                   ok=ok, attempts=attempts, detail=detail[:2000]))
    session.flush()


def notifications(session: Session, escalation_id: str) -> list[NotificationLogRow]:
    return list(session.scalars(select(NotificationLogRow)
                                .where(NotificationLogRow.escalation_id == escalation_id)
                                .order_by(NotificationLogRow.id)))


# --------------------------------------------------------------------------- watermarks
def _wm_key(asset_id: str, code: str) -> str:
    return f"tarp_wm:{asset_id}:{code}"


def watermark(session: Session, asset_id: str, code: str) -> datetime | None:
    row = session.get(Meta, _wm_key(asset_id, code))
    return None if row is None else datetime.fromisoformat(row.value)


def set_watermark(session: Session, asset_id: str, code: str, at: datetime) -> None:
    key = _wm_key(asset_id, code)
    row = session.get(Meta, key)
    if row is None:
        session.add(Meta(key=key, value=at.isoformat()))
    else:
        row.value = at.isoformat()
    session.flush()
