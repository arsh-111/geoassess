"""Alert timeline, acknowledgements (verdicts, field verification) and the background
re-evaluation of an asset."""

from __future__ import annotations

from datetime import UTC, datetime

from ...analytics.accessor import AssetData
from ...contracts import schemas as s
from ...db import session_scope
from ..assets import service as assets
from ..audit import service as audit
from ..common.errors import Invalid, NotFound, Unavailable
from . import ml
from . import repository as repo
from .runtime import _dt, _memo_once, _parse_time, _replayed, _run, jsonable, load, log
from .service import behaviour_of, status_by_code

ALERT_FIELDS = set(s.AlertEpisode.model_fields)


def _episodes(ad: AssetData) -> list[dict]:
    def build() -> list[dict]:
        fn = ml.require("alerts", "alert_history")
        r = ml.as_dict(_run(_replayed, fn, ad, since=None, until=None))
        if isinstance(r, dict):
            r = r.get("episodes", [])
        out = []
        for e in r or []:
            e = jsonable({k: v for k, v in ml.as_dict(e).items() if k in ALERT_FIELDS})
            for k in ("acknowledged", "acknowledged_by", "acknowledged_at",
                      "acknowledgement_note", "verdict", "verdict_by", "verdict_at",
                      "field_cause", "inspected_at"):
                e.pop(k, None)
            out.append(s.AlertEpisode.model_validate(e).model_dump())
        return sorted(out, key=lambda e: (e["start"], e["id"]))

    return _memo_once(ad, ("alerts",), build, persist=True)


def _with_acks(asset_id: str, episodes: list[dict]) -> list[s.AlertEpisode]:
    with session_scope() as session:
        acks = {k: (a.acknowledged_by, a.acknowledged_at, a.note, a.verdict, a.verdict_by,
                    a.verdict_at, a.field_cause, a.inspected_at)
                for k, a in repo.acks(session, asset_id).items()}
    out = []
    for e in episodes:
        a = acks.get(e["id"])
        if a is not None:
            e = {**e, "acknowledged": True, "acknowledged_by": a[0],
                 "acknowledged_at": _dt(a[1]), "acknowledgement_note": a[2] or None,
                 "verdict": a[3], "verdict_by": a[4],
                 "verdict_at": _dt(a[5]) if a[5] is not None else None,
                 "field_cause": a[6], "inspected_at": _dt(a[7]) if a[7] is not None else None}
        out.append(s.AlertEpisode(**e))
    return out


def _markers(asset_id: str) -> list[s.EventMarker]:
    out = []
    for e in assets.ground_truth(asset_id):
        codes = sorted(set(e["expected"]) | set(e.get("sensor_onsets") or {}))
        out.append(s.EventMarker(event_id=e["event_id"], category=e["category"],
                                 start=e["start"], description=e["description"],
                                 sensors=codes))
    return sorted(out, key=lambda m: m.start)


def alert_timeline(asset_id: str, since: str | None = None,
                   until: str | None = None) -> s.AlertTimeline:
    t0, t1 = _parse_time(since, "since"), _parse_time(until, "until")
    if t0 is not None and t1 is not None and t1 < t0:
        raise Invalid("until must not be before since")
    ad = load(asset_id)
    episodes = _episodes(ad)
    if t0 is not None:
        episodes = [e for e in episodes if e["end"] is None or _dt(e["end"]) >= t0]
    if t1 is not None:
        episodes = [e for e in episodes if _dt(e["start"]) <= t1]
    start, end = ad.data_range()
    now = datetime.now(UTC)
    w0 = t0 or (_dt(start) if start is not None else now)
    w1 = t1 or (_dt(end) if end is not None else now)
    markers = [m for m in _markers(asset_id) if w0 <= _dt(m.start) <= w1]
    return s.AlertTimeline(asset_id=asset_id, start=w0, end=w1,
                           episodes=_with_acks(asset_id, episodes), events=markers)


def acknowledge_alert(asset_id: str, alert_id: str, body: s.AlertAck) -> s.AlertEpisode:
    ad = load(asset_id)
    episode = next((e for e in _episodes(ad) if e["id"] == alert_id), None)
    if episode is None:
        raise NotFound(f"alert '{alert_id}' not found on asset '{asset_id}'")
    with session_scope() as session:
        assets.get_or_404(session, asset_id)
        prev = repo.acks(session, asset_id).get(alert_id)
        before = None if prev is None else _ack_state(prev)
        # an omitted verdict keeps the stored one; an explicit value (or null) replaces it and
        # records verdict_by/verdict_at. A verdict on an already-acknowledged episode keeps the
        # acknowledgement's name, time and note (the body's note is appended, see repo).
        verdict = body.verdict if "verdict" in body.model_fields_set else repo.KEEP
        now = datetime.now(UTC)
        # field verification: an omitted field_cause keeps the stored one (like verdict)
        field = repo.KEEP
        if "field_cause" in body.model_fields_set:
            field = (body.field_cause,
                     None if body.field_cause is None else (body.inspected_at or now))
        row = repo.upsert_ack(session, asset_id, alert_id, body.acknowledged_by.strip(),
                              now, body.note, verdict, field)
        after = _ack_state(row)
        actor = body.acknowledged_by.strip()
        if prev is None or (verdict is repo.KEEP and field is repo.KEEP):
            audit.record(session, action="alert.ack", entity_type="alert", entity_id=alert_id,
                         asset_id=asset_id, actor=actor, before=before, after=after,
                         note=body.note or "")
        if verdict is not repo.KEEP:
            audit.record(session, action="alert.verdict", entity_type="alert",
                         entity_id=alert_id, asset_id=asset_id, actor=actor, before=before,
                         after=after, note=body.note or "")
        if field is not repo.KEEP:
            audit.record(session, action="alert.field_verification", entity_type="alert",
                         entity_id=alert_id, asset_id=asset_id, actor=actor, before=before,
                         after=after, note=body.note or "")
    return _with_acks(asset_id, [episode])[0]


def _ack_state(row) -> dict:
    return {"acknowledged_by": row.acknowledged_by, "acknowledged_at": row.acknowledged_at,
            "note": row.note, "verdict": row.verdict, "verdict_by": row.verdict_by,
            "verdict_at": row.verdict_at, "field_cause": row.field_cause,
            "inspected_at": row.inspected_at}


# --------------------------------------------------------------------------- self-alerting
def evaluate_asset(asset_id: str, window_days: int = 14) -> dict:
    """Re-evaluate one asset (status, behaviour, alert history) and warm the caches.
    Used by the gateway's background evaluator. Returns a short summary."""
    rows = status_by_code(asset_id)
    ad = load(asset_id)
    warnings: list[str] = []
    try:
        warnings = [w.id for w in behaviour_of(asset_id, window_days).warnings]
    except (Invalid, Unavailable):
        log.warning("behaviour of %s unavailable during evaluation", asset_id)
    episodes = _episodes(ad)
    active = [e["id"] for e in episodes if e["end"] is None and e["level"] == "ALERT"]
    return {"asset_id": asset_id, "version": ad.version,
            "alert_sensors": sorted(c for c, r in rows.items() if r["status"] == "ALERT"),
            "active_alert_episodes": active, "warnings": warnings}
