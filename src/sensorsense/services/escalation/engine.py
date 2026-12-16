"""Escalation engine: TARP crossings -> escalations, the state machine, deadlines, notifications.

State machine (``EscalationUpdate.action``)::

    acknowledge     open | escalated            -> acknowledged
    record_action   acknowledged | actioned     -> actioned      (text = what was done)
    note            any state except closed     -> unchanged     (text required)
    close           actioned                    -> closed        (text = closing note)
    (deadline)      open | acknowledged | escalated, live only -> escalated, next role

Anything else is a 409. A crossing to a higher TARP level opens an escalation with the level's
required actions, responsible role and ``deadline = triggered_at + response_time_h``. When the
scheduler tick finds a live escalation past its deadline it marks it ``escalated``, hands it to
the next role of the level's ``escalation_chain`` and sets a new deadline (now + response time).

Crossings replayed from past (demo) data are ``historical=True``: they are recorded with the
reading's timestamps and are never escalated in real time, and nothing is notified for them.
Live crossings are those after the per-instrument watermark (the last reading evaluated).

Every transition writes an audit event; notifications go out after the commit, and a failure
is recorded on the escalation (history + ``last_notify_error``) and in ``notification_log``
without breaking the caller.
"""

from __future__ import annotations

import logging
import secrets
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pandas as pd

from ... import notify
from ...contracts import schemas as s
from ...db import session_scope
from ...db.models import EscalationRow
from ..audit import service as audit
from ..common.errors import Conflict, Invalid, NotFound
from . import design
from . import repository as repo

log = logging.getLogger("sensorsense.escalation")
SYSTEM = "system"
STATUSES = ("open", "acknowledged", "actioned", "closed", "escalated")
TRANSITIONS: dict[str, tuple[frozenset[str], str | None, str]] = {
    "acknowledge": (frozenset({"open", "escalated"}), "acknowledged", "acknowledged"),
    "record_action": (frozenset({"acknowledged", "actioned"}), "actioned", "action"),
    "note": (frozenset({"open", "acknowledged", "actioned", "escalated"}), None, "note"),
    "close": (frozenset({"actioned"}), "closed", "closed"),
}
TEXT_REQUIRED = {"record_action": "describe the action taken",
                 "note": "a note needs text",
                 "close": "closing an escalation needs a closing note"}

_clock: Callable[[], datetime] = design.now


def set_clock(fn: Callable[[], datetime] | None) -> None:
    """Replace the engine's clock (tests use a fake clock); ``None`` restores real time."""
    global _clock
    _clock = fn or design.now


def now() -> datetime:
    return aware(_clock())


def aware(t) -> datetime | None:
    if t is None:
        return None
    if isinstance(t, datetime) and not isinstance(t, pd.Timestamp):
        return t if t.tzinfo is not None else t.replace(tzinfo=UTC)
    return design._aware(t)


def new_id() -> str:
    return "esc-" + secrets.token_hex(6)


# --------------------------------------------------------------------------- schema mapping
def snapshot(row: EscalationRow) -> dict:
    return {"status": row.status, "assignee_role": row.assignee_role,
            "deadline": aware(row.deadline).isoformat() if row.deadline else None,
            "level": row.level, "historical": bool(row.historical)}


def to_schema(row: EscalationRow, hist) -> s.Escalation:
    return s.Escalation(
        id=row.id, asset_id=row.asset_id, sensor_code=row.sensor_code, level=row.level,
        triggered_at=aware(row.triggered_at), required_actions=list(row.required_actions or []),
        assignee_role=row.assignee_role or "", deadline=aware(row.deadline),
        status=row.status, historical=bool(row.historical),
        history=[s.EscalationAction(at=aware(h.at), actor=h.actor, kind=h.kind, text=h.text or "")
                 for h in hist])


# --------------------------------------------------------------------------- crossings
def _rank_of(plan: dict) -> dict[str, int]:
    return {lv["name"]: int(lv["rank"]) for lv in plan["levels"]}


def upward(plan: dict, crossings: list[dict]) -> list[dict]:
    """Crossings to a higher level (only those open escalations)."""
    rank = _rank_of(plan)
    return [c for c in crossings
            if rank.get(c["to_level"], -1) > rank.get(c["from_level"], -1)]


def _level(plan: dict, name: str) -> dict:
    return next(lv for lv in plan["levels"] if lv["name"] == name)


def open_escalation(session, asset_id: str, code: str, plan: dict, plan_version: int,
                    crossing: dict, historical: bool, actor: str = SYSTEM) -> EscalationRow | None:
    """Create the escalation of one upward crossing (None if it already exists)."""
    at = aware(crossing["at"])
    lv = _level(plan, crossing["to_level"])
    if repo.find_escalation(session, asset_id, code, lv["name"], at) is not None:
        return None
    rt = lv.get("response_time_h")
    row = EscalationRow(
        id=new_id(), asset_id=asset_id, sensor_code=code, level=lv["name"],
        level_rank=int(lv["rank"]), plan_version=plan_version, triggered_at=at,
        required_actions=list(lv.get("required_actions") or []),
        assignee_role=lv.get("responsible_role") or "",
        escalation_chain=list(lv.get("escalation_chain") or []), chain_index=0,
        response_time_h=rt, deadline=at + timedelta(hours=float(rt)) if rt else None,
        status="open", historical=historical, trigger=str(crossing.get("trigger") or ""),
        value=crossing.get("value"),
        data_quality_caveat=bool(crossing.get("data_quality_caveat", False)),
        created_at=now(), updated_at=now())
    repo.add_escalation(session, row)
    caveat = " (data-quality caveat: a reading near the crossing is flagged)" \
        if row.data_quality_caveat else ""
    repo.add_history(session, row.id, at if historical else now(), actor, "note",
                     f"Opened by TARP crossing {crossing['from_level']} -> {lv['name']}: "
                     f"{row.trigger}{caveat}" + (" [historical replay]" if historical else ""))
    return row


def _evaluate_all(asset_id: str) -> list[tuple[str, dict, int, dict]]:
    """[(code, plan, plan_version, evaluation)] for every instrument with a TARP plan."""
    from ..sensors import service as sensors

    with session_scope() as session:
        rows = repo.sensors_with_plans(session, asset_id)
        if not rows:
            return []
        items = []
        for r in rows:
            plan = repo.current_plan(session, r.id)
            env = repo.envelope(session, r.id)
            items.append((r.code, {"levels": plan.levels}, plan.version,
                          None if env is None else envelope_dict(env),
                          repo.design_stamp(session, r.id)))
    ad = sensors.load_asset_data(asset_id)
    out = []
    for code, plan, version, env, stamp in items:
        if not ad.has(code):
            continue
        try:
            out.append((code, plan, version, design.evaluate(ad, code, plan, env, stamp)))
        except Exception:
            log.exception("TARP evaluation of %s/%s failed", asset_id, code)
    return out


def envelope_dict(env) -> dict:
    return {"basis": env.basis, "load_driver": env.load_driver, "points": env.points,
            "source": env.source}


def _last_ts(result: dict) -> datetime | None:
    return aware(result.get("last_ts"))


def replay_historical(asset_id: str, codes: list[str] | None = None) -> int:
    """Record every past upward crossing as a historical escalation (never escalated in real
    time, never notified). An escalation whose level was later cleared is closed by the replay;
    one still active at the end of the data stays open. Moves the watermark to the last reading."""
    created = 0
    for code, plan, version, result in _evaluate_all(asset_id):
        if codes is not None and code not in codes:
            continue
        crossings = result.get("crossings") or []
        rank = _rank_of(plan)
        n = 0
        with session_scope() as session:
            for i, c in enumerate(crossings):
                if c not in upward(plan, [c]):
                    continue
                row = open_escalation(session, asset_id, code, plan, version, c, True)
                if row is None:
                    continue
                n += 1
                r = rank[c["to_level"]]
                cleared = next((d for d in crossings[i + 1:] if rank.get(d["to_level"], 0) < r),
                               None)
                if cleared is not None:
                    at = aware(cleared["at"])
                    row.status, row.updated_at = "closed", at
                    repo.add_history(session, row.id, at, SYSTEM, "closed",
                                     f"Level cleared ({cleared['from_level']} -> "
                                     f"{cleared['to_level']}) [historical replay]")
            last = _last_ts(result)
            if last is not None:
                repo.set_watermark(session, asset_id, code, last)
            if n:
                audit.record(session, action="escalation.replay", entity_type="sensor",
                             entity_id=code, asset_id=asset_id, after={"escalations": n},
                             note="historical crossings replayed from past data")
        created += n
    return created


def process_live(asset_id: str) -> list[str]:
    """Open live escalations for upward crossings after each instrument's watermark."""
    opened: list[str] = []
    for code, plan, version, result in _evaluate_all(asset_id):
        last = _last_ts(result)
        with session_scope() as session:
            wm = repo.watermark(session, asset_id, code)
            if wm is None:           # first look at this instrument: past data is history
                if last is not None:
                    repo.set_watermark(session, asset_id, code, last)
                continue
            wm = aware(wm)
            for c in upward(plan, result.get("crossings") or []):
                if aware(c["at"]) <= wm:
                    continue
                row = open_escalation(session, asset_id, code, plan, version, c, False)
                if row is None:
                    continue
                audit.record(session, action="escalation.open", entity_type="escalation",
                             entity_id=row.id, asset_id=asset_id, after=snapshot(row),
                             note=f"{code}: {c['from_level']} -> {c['to_level']} "
                                  f"({row.trigger})")
                opened.append(row.id)
            if last is not None and last > wm:
                repo.set_watermark(session, asset_id, code, last)
    for eid in opened:
        notify_escalation(eid, "escalation.opened")
    return opened


def process_live_safe(asset_id: str) -> list[str]:
    try:
        return process_live(asset_id)
    except Exception:  # never break the caller (ingest, scheduler)
        log.exception("live TARP processing of %s failed", asset_id)
        return []


# --------------------------------------------------------------------------- state machine
def update(asset_id: str, escalation_id: str, body: s.EscalationUpdate) -> s.Escalation:
    actor = body.actor.strip()
    if not actor:
        raise Invalid("actor must not be blank")
    allowed, target, kind = TRANSITIONS[body.action]
    text = (body.text or "").strip()
    with session_scope() as session:
        from ..assets import service as assets

        assets.get_or_404(session, asset_id)
        row = repo.get_escalation(session, escalation_id)
        if row is None or row.asset_id != asset_id:
            raise NotFound(f"escalation '{escalation_id}' not found on asset '{asset_id}'")
        if row.status not in allowed:
            raise Conflict(f"cannot {body.action.replace('_', ' ')} an escalation that is "
                           f"{row.status} (allowed from: {', '.join(sorted(allowed))})")
        if body.action in TEXT_REQUIRED and not text:
            raise Invalid(TEXT_REQUIRED[body.action])
        before = snapshot(row)
        t = now()
        if target is not None:
            row.status = target
        row.updated_at = t
        if body.action == "close":
            text = f"{text} (closed by {actor})"
        repo.add_history(session, row.id, t, actor, kind, text)
        audit.record(session, action=f"escalation.{body.action}", entity_type="escalation",
                     entity_id=row.id, asset_id=asset_id, actor=actor, before=before,
                     after=snapshot(row), note=text)
        hist = repo.history(session, [row.id])[row.id]
        return to_schema(row, hist)


def tick(at: datetime | None = None) -> list[str]:
    """Deadline check (scheduler tick): escalate live escalations past their deadline."""
    t = aware(at) if at is not None else now()
    escalated: list[str] = []
    with session_scope() as session:
        for row in repo.due_escalations(session, t):
            if row.historical:                    # defensive; the query excludes them
                continue
            before = snapshot(row)
            chain = list(row.escalation_chain or [])
            prev = row.assignee_role or "(unassigned)"
            if row.chain_index < len(chain):
                row.assignee_role = chain[row.chain_index]
                row.chain_index += 1
                hours = float(row.response_time_h or 24.0)
                row.deadline = t + timedelta(hours=hours)
                text = (f"Deadline passed without {_missing(row.status)}; escalated from "
                        f"{prev} to {row.assignee_role} (new deadline in {hours:g} h)")
            else:
                row.deadline = None
                text = (f"Deadline passed without {_missing(row.status)}; the escalation chain "
                        f"is exhausted, still assigned to {prev}")
            row.status, row.updated_at = "escalated", t
            repo.add_history(session, row.id, t, SYSTEM, "escalated", text)
            audit.record(session, action="escalation.escalate", entity_type="escalation",
                         entity_id=row.id, asset_id=row.asset_id, before=before,
                         after=snapshot(row), note=text)
            escalated.append(row.id)
    for eid in escalated:
        notify_escalation(eid, "escalation.escalated")
    return escalated


def _missing(status: str) -> str:
    return "the required action" if status == "acknowledged" else "acknowledgement"


# --------------------------------------------------------------------------- notifications
def _event(row: EscalationRow, kind: str) -> notify.NotificationEvent:
    verb = "escalated" if kind == "escalation.escalated" else "opened"
    deadline = aware(row.deadline)
    lines = [f"Asset: {row.asset_id}", f"Instrument: {row.sensor_code}",
             f"TARP level: {row.level}", f"Trigger: {row.trigger}",
             f"Triggered at: {aware(row.triggered_at).isoformat()}",
             f"Assigned to: {row.assignee_role or '(unassigned)'}",
             f"Deadline: {deadline.isoformat() if deadline else 'none'}"]
    if row.required_actions:
        lines.append("Required actions:")
        lines += [f"  - {a}" for a in row.required_actions]
    if row.data_quality_caveat:
        lines.append("Caveat: a reading near the crossing is flagged by quality checks.")
    return notify.NotificationEvent(
        kind=kind, asset_id=row.asset_id,
        subject=f"{row.level} on {row.asset_id}/{row.sensor_code}: escalation {verb}",
        body="\n".join(lines), escalation_id=row.id, sensor_code=row.sensor_code,
        level=row.level, assignee_role=row.assignee_role, deadline=deadline,
        required_actions=tuple(row.required_actions or ()))


def notify_escalation(escalation_id: str, kind: str) -> list[notify.NotificationResult]:
    """Send (after the escalation's transaction committed) and record the outcome. Never
    raises."""
    try:
        with session_scope() as session:
            row = repo.get_escalation(session, escalation_id)
            if row is None or row.historical:
                return []
            event = _event(row, kind)
        results = notify.dispatch(event)
        with session_scope() as session:
            row = repo.get_escalation(session, escalation_id)
            if row is None:
                return results
            errors = []
            for r in results:
                repo.log_notification(session, asset_id=row.asset_id, escalation_id=row.id,
                                      event=kind, notifier=r.notifier, ok=r.ok,
                                      attempts=r.attempts, detail=r.detail)
                hk = "notified" if r.ok else "notify_failed"
                repo.add_history(session, row.id, now(), SYSTEM, hk,
                                 f"{r.notifier}: {r.detail}".strip())
                if not r.ok:
                    errors.append(f"{r.notifier}: {r.detail}")
            row.last_notify_error = "; ".join(errors) or None
            audit.record(session, action="escalation.notify", entity_type="escalation",
                         entity_id=row.id, asset_id=row.asset_id,
                         after={"event": kind, "results": [
                             {"notifier": r.notifier, "ok": r.ok, "detail": r.detail,
                              "attempts": r.attempts} for r in results]})
        return results
    except Exception:
        log.exception("recording notifications of %s failed", escalation_id)
        return []
