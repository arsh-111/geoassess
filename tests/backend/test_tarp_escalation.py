"""v0.6 Phase 2 (backend): migration 0008, design envelopes, TARP plans and status, the two-signal
health, escalations (state machine, deadlines with a fake clock, historical replay), notifiers
(fake SMTP, local HTTP server) and the append-only audit log."""

from __future__ import annotations

import ast
import inspect
import json
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pandas as pd
import pytest
import sqlalchemy as sa
from tests.backend import fakes

from sensorsense import db, notify
from sensorsense.db.models import AuditEventRow, NotificationLogRow
from sensorsense.notify import NotificationEvent, NotificationResult
from sensorsense.services.assets import templates
from sensorsense.services.audit import repository as audit_repo
from sensorsense.services.escalation import design, engine
from sensorsense.services.escalation import evaluate as fallback
from sensorsense.services.sensors import service as sensors

from .conftest import API, create

STEP_AT = pd.Timestamp("2026-09-01 00:00")          # fakes: EV-OFFSET 30 d before the end
CROSS_AT = datetime(2026, 9, 1, 3, tzinfo=UTC)      # + 3 h persistence


def url(a: str, c: str | None = None, tail: str = "") -> str:
    return f"{API}/assets/{a}" + (f"/sensors/{c}" if c else "") + tail


def problem(res, status: int) -> dict:
    assert res.status_code == status, res.text
    assert res.headers["content-type"].startswith("application/problem+json")
    body = res.json()
    assert body["status"] == status and body["title"] and body["detail"]
    return body


class RecordingNotifier:
    name = "fake"

    def __init__(self, fail: bool = False, raise_: bool = False):
        self.events: list[NotificationEvent] = []
        self.fail, self.raise_ = fail, raise_

    def send(self, event):
        self.events.append(event)
        if self.raise_:
            raise ConnectionError("boom")
        return NotificationResult(self.name, not self.fail, "fake failure" if self.fail else "ok")


@pytest.fixture(autouse=True)
def _notifiers():
    rec = RecordingNotifier()
    notify.set_notifiers([rec])
    yield rec
    notify.set_notifiers(None)
    engine.set_clock(None)


@pytest.fixture(scope="module")
def dam(client):
    """Fake dam whose scenario carries TARP plans (PZ-01 crosses Amber at the step, PZ-02
    never) and a PZ-01 design envelope."""
    templates.set_provider(fakes.get_tarp_template)
    try:
        body = create(client, "TARP Dam", "dam", seed=4)
    finally:
        templates.set_provider(fakes.get_template)
    return body["id"]


@pytest.fixture(scope="module")
def plain_dam(client):
    return create(client, "Plain TARP Dam", "dam", seed=8)["id"]


def _audit(client, asset_id: str, **params) -> list[dict]:
    res = client.get(url(asset_id, tail="/audit"), params={"limit": 1000, **params})
    assert res.status_code == 200, res.text
    return res.json()["items"]


def _last_ts(asset_id: str, code: str) -> pd.Timestamp:
    return sensors.load_asset_data(asset_id).get_series(code)["timestamp"].iloc[-1]


# =========================================================================== migration
def test_migration_0008_upgrade_and_downgrade_on_a_0007_database(tmp_path):
    from alembic import command

    from .test_verdicts import _alembic, _engine

    new = {"design_envelope", "tarp_plan", "escalation", "escalation_history", "audit_event",
           "notification_log"}
    eng = _engine(tmp_path / "v7.db")
    try:
        with eng.begin() as conn:
            command.upgrade(_alembic(conn), "0007")
            conn.execute(sa.text("insert into asset (id, name, type, lon, lat, height, "
                                 "datum_level, description, data_version, created_at, "
                                 "updated_at) values ('a', 'A', 'dam', 0, 0, 0, 0, '', 1, "
                                 "'2026-01-01', '2026-01-01')"))
        assert not new & set(sa.inspect(eng).get_table_names())
        with eng.begin() as conn:
            command.upgrade(_alembic(conn), "0008")
        assert new <= set(sa.inspect(eng).get_table_names())
        cols = {c["name"] for c in sa.inspect(eng).get_columns("escalation")}
        assert {"status", "deadline", "historical", "escalation_chain", "chain_index"} <= cols
        with eng.begin() as conn:
            conn.execute(sa.text("insert into audit_event (at, actor, action, entity_type, "
                                 "entity_id, note) values ('2026-01-01', 'x', 'a', 'e', '1', '')"))
        for stmt in ("update audit_event set actor='y'", "delete from audit_event"):
            with pytest.raises(sa.exc.DatabaseError), eng.begin() as conn:
                conn.execute(sa.text(stmt))               # SQLite triggers: append-only
        with eng.begin() as conn:
            command.downgrade(_alembic(conn), "0007")
        assert not new & set(sa.inspect(eng).get_table_names())
        with eng.begin() as conn:
            assert conn.execute(sa.text("select count(*) from asset")).scalar() == 1
            command.upgrade(_alembic(conn), "head")
            assert conn.execute(sa.text("select version_num from alembic_version")).scalar() \
                == "0008"
    finally:
        eng.dispose()


# =========================================================================== seeding + replay
def test_seeding_loads_plans_envelopes_and_replays_historical_escalations(client, dam):
    plan = client.get(url(dam, "PZ-01", "/tarp")).json()
    assert plan["version"] == 1 and [lv["name"] for lv in plan["levels"]] == \
        ["Green", "Amber", "Red"]
    assert plan["updated_by"] == "system" and plan["source"] == "fake design report"
    env = client.get(url(dam, "PZ-01", "/envelope")).json()
    assert env["basis"] == "time" and len(env["points"]) == 2
    escs = client.get(url(dam, tail="/escalations")).json()
    assert [(e["sensor_code"], e["level"]) for e in escs] == [("PZ-01", "Amber")]
    e = escs[0]
    assert e["historical"] is True and e["status"] == "open"
    assert abs(datetime.fromisoformat(e["triggered_at"]) - CROSS_AT) <= timedelta(days=1)
    assert e["assignee_role"] == fakes.TARP_ROLES[0]
    assert e["required_actions"] == ["Inspect the instrument", "Check the reservoir log"]
    assert datetime.fromisoformat(e["deadline"]) == \
        datetime.fromisoformat(e["triggered_at"]) + timedelta(hours=24)
    actions = {a["action"] for a in _audit(client, dam)}
    assert {"tarp.create", "envelope.create", "escalation.replay"} <= actions


def test_historical_escalations_are_never_escalated_or_notified(client, dam, _notifiers):
    engine.set_clock(lambda: datetime(2030, 1, 1, tzinfo=UTC))       # far past every deadline
    assert engine.tick() == []
    e = client.get(url(dam, tail="/escalations")).json()[0]
    assert e["status"] == "open" and e["historical"]
    assert not [h for h in e["history"] if h["kind"] == "escalated"]
    assert _notifiers.events == []
    assert client.get(url(dam, tail="/escalations"),
                      params={"include_historical": False}).json() == []


def test_seeding_is_quiet_without_scenario_design_data(client, plain_dam):
    problem(client.get(url(plain_dam, "PZ-01", "/tarp")), 404)
    problem(client.get(url(plain_dam, "PZ-01", "/envelope")), 404)
    assert client.get(url(plain_dam, tail="/escalations")).json() == []


# =========================================================================== envelopes
ENV = {"basis": "time", "source": "FEM run 2024-03, section B",
       "points": [{"x": "2025-01-01T00:00:00Z", "expected": 50, "lower": 40, "upper": 60},
                  {"x": "2027-01-01T00:00:00Z", "expected": 52, "lower": 42, "upper": 62}]}


def test_envelope_crud_and_audit(client, plain_dam):
    problem(client.get(url(plain_dam, "PZ-02", "/envelope")), 404)
    problem(client.delete(url(plain_dam, "PZ-02", "/envelope")), 404)
    res = client.put(url(plain_dam, "PZ-02", "/envelope"), json=ENV)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["sensor_code"] == "PZ-02" and body["id"].startswith("env-")
    assert body["imported_by"] == "system" and len(body["points"]) == 2
    assert client.get(url(plain_dam, "PZ-02", "/envelope")).json() == body
    # replace (points given out of order are sorted)
    env2 = {**ENV, "source": "FEM run 2", "points": list(reversed(ENV["points"]))}
    res = client.put(url(plain_dam, "PZ-02", "/envelope"), json=env2)
    assert res.status_code == 200 and res.json()["source"] == "FEM run 2"
    assert res.json()["points"][0]["expected"] == 50
    st = client.get(url(plain_dam, "PZ-02", "/tarp/status")).json()
    assert st["level"] is None and st["envelope"] in ("inside", "above", "below")
    assert isinstance(st["envelope_margin"], float)
    assert client.delete(url(plain_dam, "PZ-02", "/envelope")).status_code == 204
    problem(client.get(url(plain_dam, "PZ-02", "/envelope")), 404)
    ev = [a for a in _audit(client, plain_dam, entity_type="envelope")]
    assert [a["action"] for a in ev] == ["envelope.delete", "envelope.update",
                                         "envelope.create"]          # newest first
    assert ev[1]["before"]["source"] == ENV["source"] and ev[1]["after"]["source"] == "FEM run 2"
    assert ev[0]["after"] is None and ev[0]["before"]["source"] == "FEM run 2"
    assert all(a["actor"] == "system" for a in ev)


@pytest.mark.parametrize("patch", [
    {"basis": "load"},                                                     # no load_driver
    {"basis": "load", "load_driver": "excavation"},                        # not a dam driver
    {"load_driver": "water_level"},                                        # time + driver
    {"points": [{"x": 1.0, "expected": 1, "lower": 0, "upper": 2},
                {"x": 2.0, "expected": 1, "lower": 0, "upper": 2}]},       # numbers for time
    {"points": [{"x": "2025-01-01T00:00:00Z", "expected": 5, "lower": 6, "upper": 7},
                {"x": "2026-01-01T00:00:00Z", "expected": 6, "lower": 5, "upper": 7}]},
    {"points": [ENV["points"][0], ENV["points"][0]]},                      # duplicate x
    {"points": [ENV["points"][0]]},                                        # < 2 points
    {"source": ""},
])
def test_invalid_envelope_is_422(client, plain_dam, patch):
    problem(client.put(url(plain_dam, "PZ-02", "/envelope"), json={**ENV, **patch}), 422)


def test_load_envelope_and_unknown_sensor(client, plain_dam):
    body = {"basis": "load", "load_driver": "water_level", "source": "FEM load case",
            "points": [{"x": 0, "expected": 40, "lower": 30, "upper": 50},
                       {"x": 500, "expected": 80, "lower": 70, "upper": 90}]}
    res = client.put(url(plain_dam, "PZ-01", "/envelope"), json=body)
    assert res.status_code == 200, res.text
    assert res.json()["points"][1]["x"] == 500
    assert client.get(url(plain_dam, "PZ-01", "/tarp/status")).status_code == 200
    assert client.delete(url(plain_dam, "PZ-01", "/envelope")).status_code == 204
    problem(client.put(url(plain_dam, "XX-99", "/envelope"), json=ENV), 404)
    problem(client.put(url("no-such-asset", "PZ-01", "/envelope"), json=ENV), 404)


# =========================================================================== TARP plans
def test_plan_put_versions_and_audit(client, plain_dam):
    problem(client.get(url(plain_dam, "PZ-02", "/tarp")), 404)
    body = {"levels": fakes.tarp_levels(1e6, 2e6), "source": "design memo"}
    r1 = client.put(url(plain_dam, "PZ-02", "/tarp"), json=body)
    assert r1.status_code == 200, r1.text
    assert r1.json()["version"] == 1
    body["levels"][1]["triggers"][0]["threshold"] = 5e5
    r2 = client.put(url(plain_dam, "PZ-02", "/tarp"), json=body)
    assert r2.json()["version"] == 2
    assert client.get(url(plain_dam, "PZ-02", "/tarp")).json() == r2.json()
    ev = _audit(client, plain_dam, entity_type="tarp_plan")
    assert [a["action"] for a in ev[:2]] == ["tarp.update", "tarp.create"]
    assert ev[0]["before"]["version"] == 1 and ev[0]["after"]["version"] == 2
    assert ev[0]["after"]["levels"][1]["triggers"][0]["threshold"] == 5e5
    st = client.get(url(plain_dam, "PZ-02", "/tarp/status")).json()
    assert st["level"] == "Green" and st["levels"] == ["Green", "Amber", "Red"]


@pytest.mark.parametrize("levels", [
    [{"name": "Green", "rank": 0}, {"name": "green", "rank": 1}],             # duplicate name
    [{"name": "Green", "rank": 0}, {"name": "Amber", "rank": 0}],             # duplicate rank
    [{"name": "Green", "rank": 0},
     {"name": "Amber", "rank": 1, "triggers": [{"kind": "rate", "operator": ">=",
                                                "threshold": 2}]}],            # no window
    [{"name": "Green", "rank": 0},
     {"name": "Amber", "rank": 1, "triggers": [{"kind": "value", "operator": ">=",
                                                "threshold": 2, "window_days": 3}]}],
    [{"name": "Green", "rank": -1}],
    [],
])
def test_invalid_plan_is_422(client, plain_dam, levels):
    problem(client.put(url(plain_dam, "PZ-01", "/tarp"), json={"levels": levels}), 422)


def test_tarp_status_and_since(client, dam):
    st = client.get(url(dam, "PZ-01", "/tarp/status")).json()
    assert st["level"] == "Amber" and st["rank"] == 1
    assert st["envelope"] == "inside"
    ups = [c for c in st["crossings"] if c["to_level"] == "Amber"]
    assert len(ups) == 1                       # the 1-hour spike does not persist for 3 h
    assert abs(datetime.fromisoformat(ups[0]["at"]) - CROSS_AT) <= timedelta(days=1)
    later = client.get(url(dam, "PZ-01", "/tarp/status"),
                       params={"since": "2026-09-15T00:00:00Z"}).json()
    assert later["crossings"] == [] and later["level"] == "Amber"
    problem(client.get(url(dam, "PZ-01", "/tarp/status"), params={"since": "yesterday-ish"}),
            422)
    problem(client.get(url(dam, "XX-01", "/tarp/status")), 404)
    none = client.get(url(dam, "SW-01", "/tarp/status")).json()
    assert none["level"] is None and none["envelope"] == "none"


def test_health_has_two_independent_signals(client, dam):
    h = client.get(url(dam, "PZ-01", "/health")).json()
    assert h["statistical_signal"] == h["status"]
    assert h["design_signal"]["level"] == "Amber"
    h2 = client.get(url(dam, "PZ-02", "/health")).json()
    assert h2["design_signal"]["level"] == "Green"
    assert h2["statistical_signal"] == h2["status"]
    h3 = client.get(url(dam, "SW-01", "/health")).json()
    assert h3["design_signal"] is None and h3["statistical_signal"] == h3["status"]


def test_fallback_evaluator_matches_the_ml_module(dam):
    """Both evaluators agree on the seeded instrument (crossing times and final level)."""
    from sensorsense.services.escalation import service as esc

    ad = sensors.load_asset_data(dam)
    with db.session_scope() as session:
        sensor = esc._sensor(session, dam, "PZ-01")
        plan, env, stamp = esc._design_inputs(session, sensor.id)
    ml = design.evaluate(ad, "PZ-01", plan, env, (*stamp, "ml"))
    design.use_ml(False)
    try:
        fb = design.evaluate(ad, "PZ-01", plan, env, (*stamp, "fallback"))
    finally:
        design.use_ml(True)
    assert fb["engine"] == "backend fallback"
    assert fb["level"] == ml["level"] == "Amber"
    want = [(_naive(c["at"]), c["to_level"]) for c in ml["crossings"]]
    assert [(_naive(c["at"]), c["to_level"]) for c in fb["crossings"]] == want


def _naive(t) -> pd.Timestamp:
    t = pd.Timestamp(t)
    return t.tz_convert(None) if t.tzinfo is not None else t


def test_fallback_rate_trigger_hysteresis_and_caveat():
    idx = pd.date_range("2026-01-01", periods=24 * 20, freq="h")
    v = [0.0] * (24 * 10) + [0.1 * i for i in range(24 * 5)] + [12.0] * (24 * 5)
    frame = pd.DataFrame({"timestamp": idx, "value": v})
    plan = {"levels": [{"name": "Green", "rank": 0},
                       {"name": "Amber", "rank": 1, "triggers": [
                           {"kind": "rate", "operator": ">=", "threshold": 2.0,
                            "window_days": 1, "persistence_hours": 6}]}]}
    r = fallback.evaluate(plan, frame, faulty=list(idx[24 * 10: 24 * 12]))
    kinds = [(c["from_level"], c["to_level"]) for c in r["crossings"]]
    assert kinds == [("Green", "Amber"), ("Amber", "Green")]       # rate 2.4/day, then flat
    up, down = r["crossings"]
    assert up["at"] >= idx[24 * 10 + 6] and up["data_quality_caveat"]
    assert down["at"] - up["at"] > pd.Timedelta(hours=6)              # hysteresis
    assert up["value"] == pytest.approx(2.4, rel=0.05)


# =========================================================================== escalations
def test_escalation_list_filters_and_errors(client, dam):
    assert len(client.get(url(dam, tail="/escalations"), params={"status": "open"}).json()) >= 1
    assert client.get(url(dam, tail="/escalations"), params={"status": "closed"}).json() == []
    problem(client.get(url(dam, tail="/escalations"), params={"status": "pending"}), 422)
    problem(client.get(url("no-such-asset", tail="/escalations")), 404)
    problem(client.post(url(dam, tail="/escalations/esc-000000000000"),
                        json={"actor": "a", "action": "acknowledge"}), 404)
    problem(client.post(url(dam, tail="/escalations/x"), json={"actor": "", "action": "note"}),
            422)
    problem(client.post(url(dam, tail="/escalations/x"), json={"actor": "a", "action": "fly"}),
            422)


def _push_above(client, asset_id: str, code: str, value: float, hours: int = 6,
                start: pd.Timestamp | None = None) -> pd.Timestamp:
    t0 = (start if start is not None else _last_ts(asset_id, code)) + pd.Timedelta(hours=1)
    readings = [{"timestamp": (t0 + pd.Timedelta(hours=i)).isoformat() + "Z", "value": value}
                for i in range(hours)]
    res = client.post(url(asset_id, code, "/readings"), json={"readings": readings})
    assert res.status_code == 200, res.text
    return t0


def test_live_crossing_state_machine_and_deadline_chain(client, dam, _notifiers):
    """PZ-02 rises above Amber in new data -> a live escalation; full lifecycle."""
    start = _last_ts(dam, "PZ-02")
    engine.set_clock(lambda: (start + pd.Timedelta(hours=7)).tz_localize("UTC").to_pydatetime())
    t0 = _push_above(client, dam, "PZ-02", 1e4)
    live = client.get(url(dam, tail="/escalations"), params={"include_historical": False}).json()
    assert len(live) == 1
    e = live[0]
    assert e["sensor_code"] == "PZ-02" and e["status"] == "open" and not e["historical"]
    assert e["level"] == "Red"                  # 1e4 clears both thresholds at once
    assert datetime.fromisoformat(e["triggered_at"]) >= t0.tz_localize("UTC")
    assert [ev.kind for ev in _notifiers.events] == ["escalation.opened"]
    assert {"notified"} <= {h["kind"] for h in e["history"]}
    eid = e["id"]
    with db.session_scope() as session:
        rows = session.scalars(sa.select(NotificationLogRow)
                               .where(NotificationLogRow.escalation_id == eid)).all()
        assert [(r.notifier, r.ok) for r in rows] == [("fake", True)]

    def post(action: str, text: str = "", actor: str = "J. Smith"):
        return client.post(url(dam, tail=f"/escalations/{eid}"),
                           json={"actor": actor, "action": action, "text": text})

    # invalid from open
    for action in ("record_action", "close"):
        problem(post(action, "x"), 409)
    # deadline passes while open -> next role, new deadline (fake clock)
    deadline = datetime.fromisoformat(e["deadline"])
    engine.set_clock(lambda: deadline + timedelta(minutes=1))
    assert engine.tick() == [eid]
    e = post("note", "looking into it").json()
    assert e["status"] == "escalated" and e["assignee_role"] == fakes.TARP_ROLES[2]
    assert datetime.fromisoformat(e["deadline"]) == deadline + timedelta(minutes=1, hours=4)
    assert [ev.kind for ev in _notifiers.events][-1] == "escalation.escalated"
    # chain exhausted on the next deadline: stays escalated, no deadline
    engine.set_clock(lambda: deadline + timedelta(hours=5))
    assert engine.tick() == [eid]
    e = client.get(url(dam, tail="/escalations"), params={"include_historical": False}).json()[0]
    assert e["status"] == "escalated" and e["deadline"] is None
    assert e["assignee_role"] == fakes.TARP_ROLES[2]
    assert engine.tick() == []
    # acknowledge (from escalated) -> acknowledged; acknowledging again is a 409
    e = post("acknowledge", "on it").json()
    assert e["status"] == "acknowledged"
    problem(post("acknowledge"), 409)
    problem(post("close", "done"), 409)
    problem(post("record_action", ""), 422)          # what was done is required
    e = post("record_action", "Lowered the reservoir by 0.5 m").json()
    assert e["status"] == "actioned"
    e = post("record_action", "Re-read the piezometer").json()
    assert e["status"] == "actioned"
    problem(post("acknowledge"), 409)
    problem(post("close", ""), 422)                  # closing note required
    e = post("close", "Readings back within design", actor="Dam safety manager").json()
    assert e["status"] == "closed"
    for action in ("acknowledge", "record_action", "note", "close"):
        problem(post(action, "x"), 409)
    kinds = [h["kind"] for h in e["history"]]
    assert kinds.count("escalated") == 2 and kinds[-1] == "closed"
    assert e["history"][-1]["actor"] == "Dam safety manager"
    assert "closed by Dam safety manager" in e["history"][-1]["text"]
    # every transition audited with actor and before/after
    ev = [a for a in _audit(client, dam, entity_type="escalation") if a["entity_id"] == eid]
    actions = [a["action"] for a in reversed(ev)]
    assert actions[0] == "escalation.open"
    for a in ("escalation.escalate", "escalation.note", "escalation.acknowledge",
              "escalation.record_action", "escalation.close", "escalation.notify"):
        assert a in actions
    ack = next(a for a in ev if a["action"] == "escalation.acknowledge")
    assert ack["actor"] == "J. Smith"
    assert ack["before"]["status"] == "escalated" and ack["after"]["status"] == "acknowledged"
    esc = next(a for a in ev if a["action"] == "escalation.escalate")
    assert esc["actor"] == "system"


def test_acknowledged_without_action_escalates_and_notifier_failure_is_recorded(client, dam):
    """A failing notifier never breaks the request; the failure is on the escalation and in
    notification_log."""
    notify.set_notifiers([RecordingNotifier(raise_=True), RecordingNotifier(fail=True)])
    start = _last_ts(dam, "PZ-02") + pd.Timedelta(hours=48)
    # drop well below (clears), then rise again -> a second live crossing
    _push_above(client, dam, "PZ-02", -1e4, hours=48)
    _push_above(client, dam, "PZ-02", 1e4, hours=6, start=start)
    live = [e for e in client.get(url(dam, tail="/escalations"),
                                  params={"include_historical": False}).json()
            if e["status"] != "closed"]
    assert len(live) == 1
    e = live[0]
    assert "notify_failed" in {h["kind"] for h in e["history"]}
    with db.session_scope() as session:
        rows = session.scalars(sa.select(NotificationLogRow)
                               .where(NotificationLogRow.escalation_id == e["id"])).all()
        assert rows and not any(r.ok for r in rows)
        from sensorsense.db.models import EscalationRow

        assert "boom" in session.get(EscalationRow, e["id"]).last_notify_error
    r = client.post(url(dam, tail=f"/escalations/{e['id']}"),
                    json={"actor": "A", "action": "acknowledge"})
    assert r.json()["status"] == "acknowledged"
    engine.set_clock(lambda: datetime.fromisoformat(e["deadline"]) + timedelta(seconds=1))
    assert engine.tick() == [e["id"]]
    after = client.get(url(dam, tail="/escalations"), params={"status": "escalated"}).json()
    assert any(x["id"] == e["id"] for x in after)
    text = [h["text"] for h in after[0]["history"] if h["kind"] == "escalated"][-1]
    assert "without the required action" in text


# =========================================================================== audit
def test_audit_repository_is_append_only():
    names = {n for n, f in inspect.getmembers(audit_repo, inspect.isfunction)
             if f.__module__ == audit_repo.__name__}
    assert names == {"insert", "select_page"}
    tree = ast.parse(Path(audit_repo.__file__).read_text(encoding="utf-8"))
    called = {n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")
              for n in ast.walk(tree) if isinstance(n, ast.Call)}
    assert not called & {"delete", "update", "merge", "execute"}
    with db.session_scope() as session:
        row = audit_repo.insert(session, actor="t", action="test.x", entity_type="t",
                                entity_id="1", asset_id="zz")
        rid = row.id
    with pytest.raises(RuntimeError, match="append-only"), db.session_scope() as session:
        session.get(AuditEventRow, rid).actor = "changed"     # ORM guard
    with pytest.raises(RuntimeError, match="append-only"), db.session_scope() as session:
        session.delete(session.get(AuditEventRow, rid))
    with pytest.raises(sa.exc.DatabaseError), db.session_scope() as session:
        session.execute(sa.text("delete from audit_event"))   # SQLite trigger
    with db.session_scope() as session:
        assert session.get(AuditEventRow, rid).actor == "t"


def test_audit_endpoint_paging_errors_and_alert_level(client, plain_dam):
    res = client.patch(url(plain_dam, "PZ-01"), json={"alert_level": 77.5})
    assert res.status_code == 200, res.text
    client.patch(url(plain_dam, "PZ-01"), json={"description": "no threshold change"})
    ev = _audit(client, plain_dam, entity_type="sensor")
    assert len(ev) == 1 and ev[0]["action"] == "sensor.alert_level"
    assert ev[0]["before"] == {"alert_level": None} and ev[0]["after"] == {"alert_level": 77.5}
    page = client.get(url(plain_dam, tail="/audit"), params={"limit": 2, "offset": 1}).json()
    full = client.get(url(plain_dam, tail="/audit")).json()
    assert page["total"] == full["total"] and page["items"] == full["items"][1:3]
    ids = [a["id"] for a in full["items"]]
    assert ids == sorted(ids, reverse=True)
    for params in ({"limit": 0}, {"limit": 5000}, {"offset": -1}, {"limit": "x"}):
        problem(client.get(url(plain_dam, tail="/audit"), params=params), 422)
    problem(client.get(url("no-such-asset", tail="/audit")), 404)


def test_alert_ack_and_verdict_are_audited(client, monkeypatch):
    from sensorsense.services.analytics import ml

    monkeypatch.setattr(ml, "entry", fakes.fake_ml_entry)
    sensors.clear_cache()
    aid = create(client, "Audit Ack Dam", "dam", seed=6)["id"]
    eps = client.get(url(aid, tail="/alerts")).json()["episodes"]
    assert eps
    alert = eps[-1]["id"]
    ack = client.post(url(aid, tail=f"/alerts/{alert}/ack"),
                      json={"acknowledged_by": "Ann", "note": "seen"})
    assert ack.status_code == 200, ack.text
    v = client.post(url(aid, tail=f"/alerts/{alert}/ack"),
                    json={"acknowledged_by": "Bob", "verdict": "confirmed"})
    assert v.status_code == 200, v.text
    ev = _audit(client, aid, entity_type="alert")
    assert [(a["action"], a["actor"]) for a in ev] == [("alert.verdict", "Bob"),
                                                       ("alert.ack", "Ann")]
    assert ev[1]["before"] is None and ev[1]["after"]["acknowledged_by"] == "Ann"
    assert ev[0]["before"]["verdict"] is None and ev[0]["after"]["verdict"] == "confirmed"


def test_deleting_the_asset_keeps_its_audit_rows(client):
    aid = create(client, "Short-lived Dam", "dam", seed=9)["id"]
    client.patch(url(aid, "PZ-01"), json={"alert_level": 1.0})
    assert client.delete(url(aid)).status_code == 204
    with db.session_scope() as session:
        n = session.scalar(sa.select(sa.func.count()).select_from(AuditEventRow)
                           .where(AuditEventRow.asset_id == aid))
    assert n == 1


# =========================================================================== notifiers
class FakeSMTP:
    sent: list = []
    fail = False

    def __init__(self, host, port, timeout=None):
        self.host, self.port, self.calls = host, port, []
        if FakeSMTP.fail:
            raise OSError("connection refused")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self):
        self.calls.append("starttls")

    def login(self, user, password):
        self.calls.append(("login", user, password))

    def send_message(self, msg):
        FakeSMTP.sent.append((self.host, self.port, self.calls, msg))


EVENT = NotificationEvent(kind="escalation.opened", asset_id="a", subject="Amber on a/PZ-01",
                          body="line 1\nline 2", escalation_id="esc-1", sensor_code="PZ-01",
                          level="Amber", deadline=datetime(2026, 1, 1, tzinfo=UTC),
                          required_actions=("Inspect",))


def test_smtp_notifier_uses_env_config_only():
    FakeSMTP.sent.clear()
    FakeSMTP.fail = False
    env = {"SENSORSENSE_SMTP_HOST": "smtp.invalid", "SENSORSENSE_SMTP_PORT": "2525",
           "SENSORSENSE_SMTP_USER": "u", "SENSORSENSE_SMTP_PASSWORD": "p",
           "SENSORSENSE_SMTP_FROM": "from@example.invalid",
           "SENSORSENSE_SMTP_TO": "a@example.invalid, b@example.invalid"}
    r = notify.SmtpNotifier(smtp_class=FakeSMTP, env=env).send(EVENT)
    assert r.ok and r.notifier == "smtp"
    host, port, calls, msg = FakeSMTP.sent[0]
    assert (host, port) == ("smtp.invalid", 2525)
    assert calls == ["starttls", ("login", "u", "p")]
    assert msg["To"] == "a@example.invalid, b@example.invalid"
    assert "Amber on a/PZ-01" in msg["Subject"] and "line 2" in msg.get_content()
    r = notify.SmtpNotifier(smtp_class=FakeSMTP, env={**env, "SENSORSENSE_SMTP_TLS": "0",
                                                      "SENSORSENSE_SMTP_USER": ""}).send(EVENT)
    assert r.ok and FakeSMTP.sent[-1][2] == []
    missing = notify.SmtpNotifier(smtp_class=FakeSMTP, env={}).send(EVENT)
    assert not missing.ok and "SENSORSENSE_SMTP_HOST" in missing.detail
    FakeSMTP.fail = True
    try:
        failed = notify.SmtpNotifier(smtp_class=FakeSMTP, env=env).send(EVENT)
    finally:
        FakeSMTP.fail = False
    assert not failed.ok and "connection refused" in failed.detail


@pytest.fixture()
def http_server():
    """Local in-process HTTP server; ``codes`` is the queue of statuses to answer with."""
    state = {"codes": [], "bodies": []}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            n = int(self.headers.get("Content-Length", 0))
            state["bodies"].append(json.loads(self.rfile.read(n)))
            code = state["codes"].pop(0) if state["codes"] else 200
            self.send_response(code)
            self.end_headers()

        def log_message(self, *args):
            pass

    srv = HTTPServer(("127.0.0.1", 0), Handler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    state["url"] = f"http://127.0.0.1:{srv.server_address[1]}/hook"
    yield state
    srv.shutdown()
    srv.server_close()


def test_webhook_notifier_posts_json_with_retry(http_server):
    sleeps: list[float] = []
    wh = notify.WebhookNotifier(url=http_server["url"], timeout=2, retries=2, backoff=0.1,
                                sleep=sleeps.append)
    r = wh.send(EVENT)
    assert r.ok and r.attempts == 1
    body = http_server["bodies"][-1]
    assert body["kind"] == "escalation.opened" and body["required_actions"] == ["Inspect"]
    assert body["deadline"] == "2026-01-01T00:00:00+00:00"
    http_server["codes"] = [500, 503]
    r = wh.send(EVENT)
    assert r.ok and r.attempts == 3 and sleeps == [0.1, 0.2]
    http_server["codes"] = [500, 500, 500]
    r = wh.send(EVENT)
    assert not r.ok and r.attempts == 3 and "500" in r.detail
    http_server["codes"] = [400]
    r = wh.send(EVENT)
    assert not r.ok and r.attempts == 1                       # 4xx is final
    assert not notify.WebhookNotifier(url="").send(EVENT).ok
    assert not notify.WebhookNotifier(url="file:///etc/passwd").send(EVENT).ok


def test_webhook_unreachable_is_a_failed_result():
    r = notify.WebhookNotifier(url="http://127.0.0.1:9/none", timeout=0.5, retries=1,
                               backoff=0, sleep=lambda s: None).send(EVENT)
    assert not r.ok and r.attempts == 2


def test_notifier_selection_and_dispatch_never_raises(monkeypatch):
    notify.set_notifiers(None)
    monkeypatch.delenv("SENSORSENSE_NOTIFIERS", raising=False)
    assert [n.name for n in notify.configured()] == ["log"]
    monkeypatch.setenv("SENSORSENSE_NOTIFIERS", "log, smtp,webhook,bogus,log")
    assert [n.name for n in notify.configured()] == ["log", "smtp", "webhook"]
    monkeypatch.setenv("SENSORSENSE_NOTIFIERS", "log")
    assert [r.ok for r in notify.dispatch(EVENT)] == [True]
    notify.set_notifiers([RecordingNotifier(raise_=True), RecordingNotifier()])
    results = notify.dispatch(EVENT)
    assert [r.ok for r in results] == [False, True] and "boom" in results[0].detail
