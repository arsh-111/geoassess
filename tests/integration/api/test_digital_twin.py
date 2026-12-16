"""v0.7: field verification, field report, zone states, what-if and data origin through the
gateway (fake templates), plus migration 0009."""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from alembic import command

from sensorsense.contracts import schemas as s
from sensorsense.services.sensors import service as sensors

from .conftest import API, create
from .test_verdicts import _alembic, _engine, _episode, placeholders, problem  # noqa: F401


@pytest.fixture(scope="module")
def dam(client):
    return create(client, "Twin Dam", "dam", seed=9)


# --------------------------------------------------------------------------- field verification
def test_field_verification_round_trip_and_audit(client, dam, placeholders):  # noqa: F811
    aid = dam["id"]
    ep = _episode(client, aid)
    url = f"{API}/assets/{aid}/alerts/{ep.id}/ack"
    res = client.post(url, json={"acknowledged_by": "eng", "note": "seen"})
    assert res.status_code == 200 and res.json()["field_cause"] is None

    res = client.post(url, json={"acknowledged_by": "inspector", "note": "drain silted",
                                 "field_cause": "structural",
                                 "inspected_at": "2026-12-01T09:30:00Z"})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["field_cause"] == "structural"
    assert body["inspected_at"].startswith("2026-12-01T09:30")
    assert body["acknowledged_by"] == "eng"                       # acknowledgement kept
    assert "inspector: drain silted" in body["acknowledgement_note"]

    res = client.post(url, json={"acknowledged_by": "eng", "verdict": "confirmed"})
    assert res.json()["field_cause"] == "structural"              # omitted: kept
    sensors.clear_cache()
    eps = {e["id"]: e for e in client.get(f"{API}/assets/{aid}/alerts").json()["episodes"]}
    assert eps[ep.id]["field_cause"] == "structural"

    audit = client.get(f"{API}/assets/{aid}/audit", params={"entity_type": "alert"}).json()
    actions = [e["action"] for e in audit["items"]]
    assert "alert.field_verification" in actions
    fv = next(e for e in audit["items"] if e["action"] == "alert.field_verification")
    assert fv["actor"] == "inspector" and fv["after"]["field_cause"] == "structural"

    problem(client.post(url, json={"acknowledged_by": "eng", "field_cause": "aliens"}), 422)


def test_field_report(client, dam, placeholders):  # noqa: F811
    aid = dam["id"]
    res = client.get(f"{API}/assets/{aid}/field-report")
    assert res.status_code == 200, res.text
    rep = s.FieldReport(**res.json())
    assert rep.asset_id == aid and rep.data_origin == "synthetic"
    codes = {x.code for x in rep.sensors}
    assert {"PZ-01", "WL-01"} <= codes
    assert all(x.statistical_signal in {"OK", "WATCH", "ALERT", "UNKNOWN"} for x in rep.sensors)
    if any(v.field_cause for v in rep.verifications):
        assert sum(rep.cause_counts.values()) == sum(1 for v in rep.verifications
                                                     if v.field_cause)
    assert rep.audit_events >= 0
    problem(client.get(f"{API}/assets/nope-404/field-report"), 404)


# --------------------------------------------------------------------------- zones
def test_zone_summary(client, dam):
    aid = dam["id"]
    res = client.get(f"{API}/assets/{aid}/zones")
    assert res.status_code == 200, res.text
    zs = s.ZoneSummary(**res.json())
    by = {z.zone: z for z in zs.zones}
    assert set(by) == {"core", "toe", "slope"}                    # drivers excluded
    assert by["core"].sensor_codes == ["PZ-01", "PZ-02"]
    assert by["core"].centroid.east == pytest.approx(5.0)
    status = {r["code"]: r for r in client.get(f"{API}/assets/{aid}/status").json()["sensors"]}
    rank = {"OK": 0, "UNKNOWN": 1, "WATCH": 2, "ALERT": 3}
    worst = max((status[c]["status"] for c in ["PZ-01", "PZ-02"]), key=rank.__getitem__)
    assert by["core"].statistical_signal == worst
    for z in zs.zones:
        assert set(z.early_warning) <= set(z.sensor_codes)
        assert 0 <= z.criticality <= 100 and z.criticality_band
        assert set(z.criticality_parts) == {"design", "statistical", "departure", "shift"}


# --------------------------------------------------------------------------- what-if
def test_what_if(client, dam):
    aid = dam["id"]
    url = f"{API}/assets/{aid}/sensors/PZ-01/what-if"
    res = client.post(url, json={"adjustments": [{"driver": "water_level", "mode": "offset",
                                                  "value": 2.0}], "days": 14})
    assert res.status_code == 200, res.text
    r = s.WhatIfResult(**res.json())
    assert len(r.points) == 14 and r.unit == "kPa"
    assert r.points[-1].scenario > r.points[-1].baseline          # hydrostatic response
    assert all(p.lower <= p.scenario <= p.upper for p in r.points)
    assert [d.driver for d in r.drivers] == ["water_level"]

    past = client.post(url, json={"adjustments": [{"driver": "rainfall", "mode": "scale",
                                                   "value": 2.0}], "days": 10,
                                  "start": dam["data_start"][:10] + "T00:00:00Z"})
    problem(past, 422)                                            # needs 30 days of history

    problem(client.post(url, json={"adjustments": [{"driver": "traffic", "mode": "offset",
                                                    "value": 1}]}), 422)    # dam: no traffic
    problem(client.post(url, json={"adjustments": []}), 422)
    problem(client.post(f"{API}/assets/{aid}/sensors/WL-01/what-if",
                        json={"adjustments": [{"driver": "water_level", "mode": "offset",
                                               "value": 1}]}), 422)        # a driver
    problem(client.post(f"{API}/assets/{aid}/sensors/XX-99/what-if",
                        json={"adjustments": [{"driver": "water_level", "mode": "offset",
                                               "value": 1}]}), 404)


def test_health_has_adaptive_signal(client, dam):
    res = client.get(f"{API}/assets/{dam['id']}/sensors/PZ-01/health")
    assert res.status_code == 200, res.text
    ew = s.Health(**res.json()).early_warning
    assert ew is not None and ew.threshold > 0 and ew.zone == "core"
    assert isinstance(ew.zone_support, list)


def test_asset_origin_defaults_to_synthetic(client, dam):
    a = client.get(f"{API}/assets/{dam['id']}").json()
    assert a["data_origin"] == "synthetic" and a["source_ref"] == ""


# --------------------------------------------------------------------------- migration 0009
def test_migration_0009_up_and_down(tmp_path):
    eng = _engine(tmp_path / "m9.db")
    try:
        with eng.begin() as conn:
            command.upgrade(_alembic(conn), "0008")
            conn.execute(sa.text(
                "insert into asset (id, name, type, lon, lat, height, datum_level, description,"
                " data_version, created_at, updated_at) values ('a1', 'A', 'dam', 0, 0, 0, 0,"
                " '', 1, '2026-01-01', '2026-01-01')"))
        with eng.begin() as conn:
            command.upgrade(_alembic(conn), "0009")
            row = conn.execute(sa.text("select data_origin, source_ref from asset")).one()
        assert tuple(row) == ("synthetic", "")                     # existing rows: synthetic
        cols = {c["name"] for c in sa.inspect(eng).get_columns("alert_ack")}
        assert {"field_cause", "inspected_at"} <= cols
        with eng.begin() as conn:
            command.downgrade(_alembic(conn), "0008")
        assert "data_origin" not in {c["name"] for c in sa.inspect(eng).get_columns("asset")}
        assert "field_cause" not in {c["name"] for c in sa.inspect(eng).get_columns("alert_ack")}
    finally:
        eng.dispose()


# --------------------------------------------------------------------------- tools / MCP
def test_v07_tools_through_run_tool(client, dam):
    from sensorsense.assistant import tools

    aid = dam["id"]
    r = tools.run_tool("what_if", {"asset_id": aid, "sensor_id": "pz-01",
                                   "driver": "water_level", "change": 2.0, "days": 21})
    assert "error" not in r, r
    assert r["final"]["scenario"] > r["final"]["baseline"]
    assert len(r["trajectory"]) <= 12 and r["trajectory"][-1] == r["final"]
    assert tools.run_tool("what_if", {"asset_id": aid, "sensor_id": "PZ-01",
                                      "driver": "lava", "change": 1})["error"]
    z = tools.run_tool("zone_states", {"asset_id": aid})
    assert {x["zone"] for x in z["zones"]} == {"core", "toe", "slope"}
    t = tools.run_tool("tarp_status", {"asset_id": aid, "sensor_id": "PZ-01"})
    assert t["sensor_code"] == "PZ-01" and "level" in t
    f = tools.run_tool("field_report", {"asset_id": aid})
    assert f["asset_id"] == aid and f["sensors"]
    assert set(tools.TOOL_SPECS) == set(tools.TOOLS) - {"fleet_status"}


def test_mcp_server_registers_v07_tools():
    pytest.importorskip("mcp")
    from sensorsense.assistant import mcp_server

    names = {t.name for t in mcp_server.mcp._tool_manager.list_tools()}
    assert {"tarp_status", "zone_states", "what_if", "field_report"} <= names
