"""Report use cases: build a report from the analyses, schedule it, run due schedules.

A report is built from ``twin.field_report`` and ``twin.zone_summary`` only, so it says what
the platform shows and nothing else. Scheduled PDFs are written to ``reports_dir()/<id>.pdf``
(path built from the server-side id, never from input) and announced through the configured
notifiers. The scheduler calls ``run_due`` each cycle; a failing schedule records its error and
still moves to its next run, so one bad report never loops.
"""

from __future__ import annotations

import logging
import os
import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import select

from ... import notify
from ...contracts import schemas as s
from ...db import session_scope
from ...db.models import (
    CalibrationRow,
    DesignEnvelopeRow,
    GeneratedReportRow,
    ReportScheduleRow,
    Sensor,
    TarpPlanRow,
)
from ...reports import gistm, llm, narrative, pdf
from ..assets import service as assets
from ..audit import service as audit
from ..common.errors import Invalid, NotFound

log = logging.getLogger("sensorsense.reports")
ROOT = Path(__file__).resolve().parents[4]
KINDS = ("status", "gistm")


def reports_dir() -> Path:
    return Path(os.getenv("SENSORSENSE_REPORTS_DIR", str(ROOT / "data" / "reports")))


def _aware(dt: datetime | None) -> datetime | None:
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=UTC)


def _kind(kind: str) -> str:
    k = str(kind or "status").strip().lower()
    if k not in KINDS:
        raise Invalid(f"kind must be one of {', '.join(KINDS)}")
    return k


# --------------------------------------------------------------------------- GISTM facts
def gistm_facts(asset_id: str, rep: dict, zones: list[dict]) -> dict:
    """Platform records the GISTM checks read (``reports.gistm``)."""
    import json

    import pandas as pd

    from ..assets import repository as assets_repo
    from ..escalation import service as escalation
    from ..gateway import scheduler
    from ..sensors import service as sensors

    ad = sensors.load_asset_data(asset_id)
    response = ad.list_codes(include_drivers=False)
    end = ad.data_range()[1]
    completeness = {}
    for c in response:
        if ad.is_sparse(c) or end is None:     # manual / survey instruments: no hourly target
            continue
        t = pd.DatetimeIndex(ad.get_series(c)["timestamp"])
        completeness[c] = min(1.0, float((t > end - pd.Timedelta(days=30)).sum()) / 720.0)
    now = datetime.now(UTC)
    esc = escalation.list_escalations(asset_id, include_historical=False)
    with session_scope() as session:
        ids = select(Sensor.id).where(Sensor.asset_id == asset_id)
        n_cal = len(session.scalars(select(CalibrationRow.id)
                                    .where(CalibrationRow.sensor_id.in_(ids))).all())
        n_env = len(session.scalars(select(DesignEnvelopeRow.id)
                                    .where(DesignEnvelopeRow.sensor_id.in_(ids))).all())
        roles = sorted({lv.get("responsible_role") for p in session.scalars(
            select(TarpPlanRow).where(TarpPlanRow.sensor_id.in_(ids)))
            for lv in p.levels if lv.get("responsible_role")})
        n_sched = len(session.scalars(select(ReportScheduleRow.id).where(
            ReportScheduleRow.asset_id == asset_id)).all())
        last = session.scalar(select(GeneratedReportRow.created_at).where(
            GeneratedReportRow.asset_id == asset_id)
            .order_by(GeneratedReportRow.created_at.desc()).limit(1))
        meta = assets_repo.get_meta(session, "evaluator_last_run")
    try:
        names = [getattr(n, "name", type(n).__name__) for n in notify.configured()]
    except Exception:
        names = []
    kinds: dict[str, int] = {}
    for c in response:
        kinds[ad.spec(c).kind] = kinds.get(ad.spec(c).kind, 0) + 1
    return {
        "n_response": len(response), "kinds": kinds,
        "zones": [z["zone"] for z in zones], "completeness": completeness,
        "calibrations": n_cal, "n_envelope": n_env,
        "n_tarp": sum(1 for x in rep["sensors"]
                      if x["role"] != "driver" and x.get("design_rank") is not None),
        "scheduler": scheduler.enabled(),
        "last_evaluation": (json.loads(meta).get("at", "")[:16] if meta else None),
        "esc_open": sum(e.status != "closed" for e in esc),
        "esc_closed": sum(e.status == "closed" for e in esc),
        "esc_overdue": sum(e.status in ("open", "escalated") and e.deadline is not None
                           and _aware(e.deadline) < now for e in esc),
        "report_schedules": n_sched,
        "last_report": f"{_aware(last):%Y-%m-%d}" if last else None,
        "roles": roles, "notifiers": names,
        "audit_events": rep["audit_events"], "verifications": len(rep["verifications"]),
    }


# --------------------------------------------------------------------------- build
def build(asset_id: str, kind: str = "status", assistant: bool = False) -> dict:
    """``{title, subtitle, narrative: ReportNarrative, tables}``."""
    from ..analytics import twin

    k = _kind(kind)
    rep = twin.field_report(asset_id).model_dump(mode="json")
    zones = [z.model_dump(mode="json") for z in twin.zone_summary(asset_id).zones]
    if k == "gistm":
        return _build_gistm(asset_id, rep, zones, assistant)
    sections = narrative.status_sections(rep, zones)
    author, note = "template", ""
    if assistant:
        sections, author, note = llm.rewrite(sections)
    tables = [
        ("Instruments", [["Code", "Zone", "Statistical", "TARP", "Shift alarm"]] + [
            [x["code"], x["zone"] or "", x["statistical_signal"], x["design_level"] or "—",
             "yes" if x["early_warning"] else ""]
            for x in rep["sensors"] if x["role"] != "driver"]),
        ("Zones", [["Zone", "Criticality", "Band", "Statistical", "TARP"]] + [
            [z["zone"], f"{z['criticality']:.0f}" if z.get("criticality") is not None else "—",
             z.get("criticality_band") or "—", z["statistical_signal"],
             z.get("design_level") or "—"] for z in zones]),
    ]
    now = datetime.now(UTC)
    return {"title": f"{rep['asset_name']} — status report",
            "subtitle": f"Asset {asset_id} · generated {now:%Y-%m-%d %H:%M} UTC",
            "narrative": s.ReportNarrative(asset_id=asset_id, kind=k, generated_at=now,
                                           author=author, note=note,
                                           sections=[s.ReportSection(**x) for x in sections]),
            "tables": tables}


def _build_gistm(asset_id: str, rep: dict, zones: list[dict], assistant: bool) -> dict:
    req = gistm.load_map()
    rows = gistm.evaluate(req, gistm_facts(asset_id, rep, zones))
    sections = gistm.sections(req, rows, rep["asset_name"])
    author, note = "template", ""
    if assistant:
        sections, author, note = llm.rewrite(sections)
    now = datetime.now(UTC)
    return {"title": f"{rep['asset_name']} — GISTM monitoring evidence pack",
            "subtitle": f"Asset {asset_id} · generated {now:%Y-%m-%d %H:%M} UTC · "
                        f"{req['standard']}",
            "narrative": s.ReportNarrative(asset_id=asset_id, kind="gistm", generated_at=now,
                                           author=author, note=note,
                                           sections=[s.ReportSection(**x) for x in sections]),
            "tables": [("Requirements", [["Req.", "Principle", "Status", "Platform record"]] + [
                [r["id"], r["principle"], r["status"], r["evidence"]] for r in rows])],
            "footer": gistm.DISCLAIMER}


def get_narrative(asset_id: str, kind: str = "status", assistant: bool = False
                  ) -> s.ReportNarrative:
    return build(asset_id, kind, assistant)["narrative"]


def render_pdf(asset_id: str, kind: str = "status", assistant: bool = False
               ) -> tuple[bytes, str]:
    r = build(asset_id, kind, assistant)
    n = r["narrative"]
    footer = r.get("footer", narrative.REVIEW_NOTE) + (f" Narrative: {n.note}." if n.note
                                                        else "")
    data = pdf.render(r["title"], r["subtitle"], [x.model_dump() for x in n.sections],
                      r["tables"], footer)
    return data, n.author


# --------------------------------------------------------------------------- schedules
def next_run(cadence: str, hour: int, after: datetime) -> datetime:
    """Next run strictly after ``after``: daily at ``hour`` UTC, weekly on Mondays, monthly on
    the 1st."""
    after = _aware(after)
    t = after.replace(hour=hour, minute=0, second=0, microsecond=0)
    if cadence == "monthly":
        t = t.replace(day=1)
        while t <= after:
            t = (t + timedelta(days=32)).replace(day=1)
        return t
    while t <= after or (cadence == "weekly" and t.weekday() != 0):
        t += timedelta(days=1)
    return t


def _schedule(r: ReportScheduleRow) -> s.ReportSchedule:
    return s.ReportSchedule(id=r.id, asset_id=r.asset_id, kind=r.kind, cadence=r.cadence,
                            hour_utc=r.hour_utc, use_assistant=r.use_assistant,
                            next_run=_aware(r.next_run), last_run=_aware(r.last_run),
                            last_error=r.last_error, created_at=_aware(r.created_at))


def list_schedules(asset_id: str) -> list[s.ReportSchedule]:
    with session_scope() as session:
        assets.get_or_404(session, asset_id)
        rows = session.scalars(select(ReportScheduleRow).where(
            ReportScheduleRow.asset_id == asset_id).order_by(ReportScheduleRow.created_at))
        return [_schedule(r) for r in rows]


def create_schedule(asset_id: str, body: s.ReportScheduleCreate, actor: str = "system"
                    ) -> s.ReportSchedule:
    now = datetime.now(UTC)
    with session_scope() as session:
        assets.get_or_404(session, asset_id)
        row = ReportScheduleRow(id=f"rs-{secrets.token_hex(6)}", asset_id=asset_id,
                                kind=_kind(body.kind), cadence=body.cadence,
                                hour_utc=body.hour_utc, use_assistant=body.use_assistant,
                                next_run=next_run(body.cadence, body.hour_utc, now),
                                created_at=now)
        session.add(row)
        session.flush()
        out = _schedule(row)
        audit.record(session, action="report_schedule.create", entity_type="report_schedule",
                     entity_id=row.id, asset_id=asset_id, actor=actor,
                     after=out.model_dump(mode="json"))
        return out


def delete_schedule(asset_id: str, schedule_id: str, actor: str = "system") -> None:
    with session_scope() as session:
        row = session.get(ReportScheduleRow, schedule_id)
        if row is None or row.asset_id != asset_id:
            raise NotFound(f"report schedule '{schedule_id}' not found on asset '{asset_id}'")
        before = _schedule(row).model_dump(mode="json")
        session.delete(row)
        audit.record(session, action="report_schedule.delete", entity_type="report_schedule",
                     entity_id=schedule_id, asset_id=asset_id, actor=actor, before=before)


# --------------------------------------------------------------------------- generated
def _generated(r: GeneratedReportRow) -> s.GeneratedReport:
    return s.GeneratedReport(id=r.id, asset_id=r.asset_id, kind=r.kind,
                             schedule_id=r.schedule_id, author=r.author,
                             size_bytes=r.size_bytes, created_at=_aware(r.created_at))


def list_reports(asset_id: str) -> list[s.GeneratedReport]:
    with session_scope() as session:
        assets.get_or_404(session, asset_id)
        rows = session.scalars(select(GeneratedReportRow).where(
            GeneratedReportRow.asset_id == asset_id)
            .order_by(GeneratedReportRow.created_at.desc()).limit(200))
        return [_generated(r) for r in rows]


def report_file(asset_id: str, report_id: str) -> Path:
    with session_scope() as session:
        row = session.get(GeneratedReportRow, report_id)
        if row is None or row.asset_id != asset_id:
            raise NotFound(f"report '{report_id}' not found on asset '{asset_id}'")
    path = reports_dir() / f"{row.id}.pdf"
    if not path.is_file():
        raise NotFound(f"the file of report '{report_id}' is no longer available")
    return path


def generate(asset_id: str, kind: str, assistant: bool, schedule_id: str | None = None
             ) -> s.GeneratedReport:
    data, author = render_pdf(asset_id, kind, assistant)
    rid = f"rp-{secrets.token_hex(8)}"
    folder = reports_dir()
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / f"{rid}.pdf.part"
    tmp.write_bytes(data)
    tmp.replace(folder / f"{rid}.pdf")        # never a half-written report under its name
    with session_scope() as session:
        row = GeneratedReportRow(id=rid, asset_id=asset_id, schedule_id=schedule_id,
                                 kind=kind, author=author, size_bytes=len(data),
                                 created_at=datetime.now(UTC))
        session.add(row)
        session.flush()
        out = _generated(row)
        audit.record(session, action="report.generate", entity_type="report", entity_id=rid,
                     asset_id=asset_id, after=out.model_dump(mode="json"))
    return out


# shortcut: generated PDFs are never pruned and stay on disk after their asset is deleted;
# add a retention sweep when report volume matters.
def run_due(now: datetime | None = None) -> list[str]:
    """Generate every report whose schedule is due; returns the generated report ids."""
    now = _aware(now) or datetime.now(UTC)
    with session_scope() as session:
        due = [(r.id, r.asset_id, r.kind, r.use_assistant, r.cadence, r.hour_utc)
               for r in session.scalars(select(ReportScheduleRow)
                                        .where(ReportScheduleRow.next_run <= now))]
    done = []
    for sid, aid, kind, assistant, cadence, hour in due:
        error = None
        try:
            rep = generate(aid, kind, assistant, sid)
            done.append(rep.id)
            notify.dispatch(notify.NotificationEvent(
                kind="report.generated", asset_id=aid,
                subject=f"{kind} report for {aid} is ready",
                body=f"Download: /api/v1/assets/{aid}/reports/{rep.id}/pdf "
                     f"({rep.size_bytes} bytes, narrative by {rep.author}).",
                extra={"report_id": rep.id, "schedule_id": sid}))
        except Exception as exc:  # one schedule must not stop the others
            log.exception("scheduled report %s failed", sid)
            error = f"{type(exc).__name__}: {exc}"[:500]
        with session_scope() as session:
            row = session.get(ReportScheduleRow, sid)
            if row is not None:
                row.last_run, row.last_error = now, error
                row.next_run = next_run(cadence, hour, now)
    return done
