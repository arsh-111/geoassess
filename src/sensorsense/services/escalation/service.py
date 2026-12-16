"""Design envelopes, TARP plans, the design signal and escalations (HTTP-free use cases).

Every create / update / delete of an envelope or plan writes an audit event in the same
transaction. The contract bodies carry no actor for these, so the actor is "system" until auth
arrives (Phase 7).
"""

from __future__ import annotations

import logging
import secrets
from datetime import UTC, datetime

import numpy as np
import pandas as pd

from ...analytics.accessor import AssetData
from ...contracts import schemas as s
from ...contracts.catalog import DRIVERS
from ...db import session_scope
from ...db.models import DesignEnvelopeRow, Sensor, TarpPlanRow
from ..assets import service as assets
from ..audit import service as audit
from ..common.errors import Invalid, NotFound
from . import design, engine
from . import repository as repo

log = logging.getLogger("sensorsense.escalation")
SYSTEM = "system"


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def _sensor(session, asset_id: str, code: str) -> Sensor:
    from ..sensors import repository as sensors_repo

    assets.get_or_404(session, asset_id)
    row = sensors_repo.get(session, asset_id, str(code).strip().upper())
    if row is None:
        raise NotFound(f"sensor '{code}' not found on asset '{asset_id}'")
    return row


# --------------------------------------------------------------------------- envelopes
def _x_out(basis: str, x):
    if basis == "time":
        return datetime.fromisoformat(x) if isinstance(x, str) else x
    return float(x)


def envelope_schema(code: str, row: DesignEnvelopeRow) -> s.DesignEnvelope:
    return s.DesignEnvelope(
        id=row.id, sensor_code=code, basis=row.basis, load_driver=row.load_driver,
        points=[s.EnvelopePoint(x=_x_out(row.basis, p["x"]), expected=p["expected"],
                                lower=p["lower"], upper=p["upper"]) for p in row.points],
        source=row.source, imported_at=_aware(row.imported_at), imported_by=row.imported_by)


def _envelope_points(body: s.DesignEnvelopeCreate, asset_type: str) -> list[dict]:
    """Validated, x-sorted points as stored (time x -> ISO UTC string)."""
    if body.basis == "load":
        if body.load_driver is None:
            raise Invalid("load_driver is required when basis is 'load'")
        from ...contracts.catalog import ASSET_TYPE_INFO

        drivers = ASSET_TYPE_INFO.get(asset_type, {}).get("drivers", DRIVERS)
        if body.load_driver not in drivers:
            raise Invalid(f"load_driver must be one of the asset's drivers: "
                          f"{', '.join(drivers)}")
    elif body.load_driver is not None:
        raise Invalid("load_driver applies only to basis 'load'")
    pts = []
    for i, p in enumerate(body.points):
        if body.basis == "time":
            if not isinstance(p.x, datetime):
                raise Invalid(f"points[{i}].x must be an ISO-8601 timestamp for basis 'time'")
            x = pd.Timestamp(p.x)
            x = x.tz_localize("UTC") if x.tzinfo is None else x.tz_convert("UTC")
            key, xv = x.value, x.isoformat()
        else:
            if isinstance(p.x, datetime):
                raise Invalid(f"points[{i}].x must be a number (driver value) for basis 'load'")
            key = xv = float(p.x)
        vals = (p.expected, p.lower, p.upper)
        if not all(np.isfinite(v) for v in vals):
            raise Invalid(f"points[{i}]: expected, lower and upper must be finite")
        if not p.lower <= p.expected <= p.upper:
            raise Invalid(f"points[{i}]: needs lower <= expected <= upper")
        pts.append((key, {"x": xv, "expected": float(p.expected), "lower": float(p.lower),
                          "upper": float(p.upper)}))
    pts.sort(key=lambda kv: kv[0])
    keys = [k for k, _ in pts]
    if len(set(keys)) != len(keys):
        raise Invalid("envelope points must have distinct x values")
    return [p for _, p in pts]


def _env_audit(row: DesignEnvelopeRow) -> dict:
    return {"id": row.id, "basis": row.basis, "load_driver": row.load_driver,
            "points": len(row.points or []), "x_range": [row.points[0]["x"], row.points[-1]["x"]]
            if row.points else None, "source": row.source}


def get_envelope(asset_id: str, code: str) -> s.DesignEnvelope:
    with session_scope() as session:
        sensor = _sensor(session, asset_id, code)
        row = repo.envelope(session, sensor.id)
        if row is None:
            raise NotFound(f"{sensor.code} on '{asset_id}' has no design envelope")
        return envelope_schema(sensor.code, row)


def put_envelope(asset_id: str, code: str, body: s.DesignEnvelopeCreate,
                 actor: str = SYSTEM, note: str = "") -> s.DesignEnvelope:
    with session_scope() as session:
        sensor = _sensor(session, asset_id, code)
        points = _envelope_points(body, assets.get_or_404(session, asset_id).type)
        row = repo.envelope(session, sensor.id)
        before = None if row is None else _env_audit(row)
        if row is None:
            row = DesignEnvelopeRow(id="env-" + secrets.token_hex(6), sensor_id=sensor.id)
        row.basis, row.load_driver, row.points = body.basis, body.load_driver, points
        row.source, row.imported_at, row.imported_by = body.source, datetime.now(UTC), actor
        repo.save_envelope(session, row)
        audit.record(session, action="envelope.update" if before else "envelope.create",
                     entity_type="envelope", entity_id=sensor.code, asset_id=asset_id,
                     actor=actor, before=before, after=_env_audit(row), note=note)
        return envelope_schema(sensor.code, row)


def delete_envelope(asset_id: str, code: str, actor: str = SYSTEM) -> None:
    with session_scope() as session:
        sensor = _sensor(session, asset_id, code)
        row = repo.envelope(session, sensor.id)
        if row is None:
            raise NotFound(f"{sensor.code} on '{asset_id}' has no design envelope")
        before = _env_audit(row)
        repo.delete_envelope(session, row)
        audit.record(session, action="envelope.delete", entity_type="envelope",
                     entity_id=sensor.code, asset_id=asset_id, actor=actor, before=before)


# --------------------------------------------------------------------------- TARP plans
def plan_schema(code: str, row: TarpPlanRow) -> s.TarpPlan:
    return s.TarpPlan(sensor_code=code, version=row.version,
                      levels=[s.TarpLevelDef.model_validate(lv) for lv in row.levels],
                      source=row.source or "", updated_at=_aware(row.updated_at),
                      updated_by=row.updated_by)


def _validate_plan(body: s.TarpPlanCreate) -> list[dict]:
    names = [lv.name.strip() for lv in body.levels]
    if any(not n for n in names):
        raise Invalid("level names must not be blank")
    if len({n.lower() for n in names}) != len(names):
        raise Invalid("level names must be unique")
    ranks = [lv.rank for lv in body.levels]
    if len(set(ranks)) != len(ranks):
        raise Invalid("level ranks must be unique")
    for lv in body.levels:
        for j, t in enumerate(lv.triggers):
            if t.kind in ("rate", "tof") and t.window_days is None:
                raise Invalid(f"level {lv.name}: {t.kind} trigger {j} needs window_days")
            if t.kind == "value" and t.window_days is not None:
                raise Invalid(f"level {lv.name}: window_days applies to rate and tof "
                              "triggers only")
            if t.kind == "tof" and (t.operator != "<=" or t.threshold <= 0
                                    or t.basis != "reading"):
                raise Invalid(f"level {lv.name}: tof trigger {j} must be 'time to failure "
                              "<= N days' (N > 0) on the readings")
            if not np.isfinite(t.threshold):
                raise Invalid(f"level {lv.name}: trigger {j} threshold must be finite")
    levels = sorted(body.levels, key=lambda lv: lv.rank)
    return [lv.model_dump(mode="json") | {"name": lv.name.strip()} for lv in levels]


def get_plan(asset_id: str, code: str) -> s.TarpPlan:
    with session_scope() as session:
        sensor = _sensor(session, asset_id, code)
        row = repo.current_plan(session, sensor.id)
        if row is None:
            raise NotFound(f"{sensor.code} on '{asset_id}' has no TARP plan")
        return plan_schema(sensor.code, row)


def put_plan(asset_id: str, code: str, body: s.TarpPlanCreate, actor: str = SYSTEM,
             note: str = "") -> s.TarpPlan:
    """Store a new plan version. Past data is not escalated live: the watermark moves to the
    latest reading, so only crossings in data that arrives later open live escalations."""
    levels = _validate_plan(body)
    with session_scope() as session:
        sensor = _sensor(session, asset_id, code)
        prev = repo.current_plan(session, sensor.id)
        row = TarpPlanRow(sensor_id=sensor.id, version=(prev.version + 1) if prev else 1,
                          levels=levels, source=body.source, updated_at=datetime.now(UTC),
                          updated_by=actor)
        repo.add_plan(session, row)
        before = None if prev is None else {"version": prev.version, "levels": prev.levels,
                                            "source": prev.source}
        audit.record(session, action="tarp.update" if prev else "tarp.create",
                     entity_type="tarp_plan", entity_id=sensor.code, asset_id=asset_id,
                     actor=actor, before=before,
                     after={"version": row.version, "levels": levels, "source": row.source},
                     note=note)
        out = plan_schema(sensor.code, row)
        code_ = sensor.code
    _move_watermark(asset_id, code_)
    return out


def _move_watermark(asset_id: str, code: str) -> None:
    from ..sensors import service as sensors

    try:
        ad = sensors.load_asset_data(asset_id)
        if not ad.has(code) or not ad.has_data(code):
            return
        last = engine.aware(ad.get_series(code)["timestamp"].iloc[-1])
        with session_scope() as session:
            repo.set_watermark(session, asset_id, code, last)
    except Exception:
        log.exception("moving the TARP watermark of %s/%s failed", asset_id, code)


# --------------------------------------------------------------------------- design signal
def _design_inputs(session, sensor_id: int) -> tuple[dict | None, dict | None, tuple]:
    plan = repo.current_plan(session, sensor_id)
    env = repo.envelope(session, sensor_id)
    return (None if plan is None else {"levels": plan.levels},
            None if env is None else engine.envelope_dict(env),
            repo.design_stamp(session, sensor_id))


def plan_of(asset_id: str, code: str) -> dict | None:
    """The current TARP plan of an instrument as ``{"levels": [...]}``, or None."""
    with session_scope() as session:
        sensor = _sensor(session, asset_id, code)
        return _design_inputs(session, sensor.id)[0]


def design_signal(ad: AssetData, code: str, since: datetime | None = None,
                  max_crossings: int | None = None) -> s.TarpStatus | None:
    """``Health.design_signal``: None when the instrument has neither plan nor envelope."""
    with session_scope() as session:
        sensor = _sensor(session, ad.asset_id, code)
        plan, env, stamp = _design_inputs(session, sensor.id)
    if plan is None and env is None:
        return None
    result = design.evaluate(ad, sensor.code, plan, env, stamp)
    return design.status(sensor.code, result, since, max_crossings)


def tarp_status(asset_id: str, code: str, since: str | None = None) -> s.TarpStatus:
    t0 = None
    if since is not None and str(since).strip():
        try:
            t0 = engine.aware(pd.Timestamp(str(since).strip()))
        except (ValueError, TypeError) as exc:
            raise Invalid(f"since is not an ISO-8601 timestamp: {since!r}") from exc
    from ..sensors import service as sensors

    with session_scope() as session:
        sensor = _sensor(session, asset_id, code)
    out = design_signal(sensors.load_asset_data(asset_id), sensor.code, t0)
    return out if out is not None else s.TarpStatus(sensor_code=sensor.code, level=None,
                                                    rank=None)


# --------------------------------------------------------------------------- escalations
def list_escalations(asset_id: str, status: str | None = None,
                     include_historical: bool = True) -> list[s.Escalation]:
    st = (status or "").strip().lower() or None
    if st is not None and st not in engine.STATUSES:
        raise Invalid(f"status must be one of {', '.join(engine.STATUSES)}")
    with session_scope() as session:
        assets.get_or_404(session, asset_id)
        rows = repo.escalations(session, asset_id, st, include_historical)
        hist = repo.history(session, [r.id for r in rows])
        return [engine.to_schema(r, hist[r.id]) for r in rows]


def update_escalation(asset_id: str, escalation_id: str,
                      body: s.EscalationUpdate) -> s.Escalation:
    return engine.update(asset_id, escalation_id, body)


# --------------------------------------------------------------------------- seeding
def seed_from_generated(asset_id: str, gen) -> dict:
    """Load a scenario's design envelopes and TARP plans (``GeneratedAsset.design_envelopes``
    / ``tarp_plans``) and replay their crossings into historical escalations. Invalid entries
    are skipped with a log line; this never fails the asset creation."""
    envs = dict(getattr(gen, "design_envelopes", None) or {})
    plans = dict(getattr(gen, "tarp_plans", None) or {})
    done = {"envelopes": 0, "plans": 0, "escalations": 0}
    if not envs and not plans:
        return done
    for code, raw in envs.items():
        try:
            put_envelope(asset_id, code, s.DesignEnvelopeCreate.model_validate(audit.plain(raw)),
                         note="scenario seed")
            done["envelopes"] += 1
        except Exception:
            log.exception("seeding the design envelope of %s/%s failed", asset_id, code)
    for code, raw in plans.items():
        try:
            body = s.TarpPlanCreate.model_validate(audit.plain(raw))
            levels = _validate_plan(body)
            with session_scope() as session:
                sensor = _sensor(session, asset_id, code)
                if repo.current_plan(session, sensor.id) is not None:
                    continue
                repo.add_plan(session, TarpPlanRow(sensor_id=sensor.id, version=1,
                                                   levels=levels, source=body.source,
                                                   updated_at=datetime.now(UTC),
                                                   updated_by=SYSTEM))
                audit.record(session, action="tarp.create", entity_type="tarp_plan",
                             entity_id=sensor.code, asset_id=asset_id,
                             after={"version": 1, "levels": levels, "source": body.source},
                             note="scenario seed")
            done["plans"] += 1
        except Exception:
            log.exception("seeding the TARP plan of %s/%s failed", asset_id, code)
    if done["plans"]:
        try:
            done["escalations"] = engine.replay_historical(asset_id)
        except Exception:
            log.exception("replaying the TARP crossings of %s failed", asset_id)
    return done
