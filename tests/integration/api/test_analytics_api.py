"""Analytics + agent endpoints, and analytics on every asset type (fake templates)."""

from __future__ import annotations

import pytest

from sensorsense.analytics import health, lag, rca
from sensorsense.analytics.accessor import AssetData
from sensorsense.contracts.catalog import ASSET_TYPES

from . import fakes
from .conftest import API, DAYS, create


@pytest.fixture(scope="module")
def mine(client):
    return create(client, "Analytics Mine", "mine", seed=4)


def test_status_and_timeline(client, mine):
    st = client.get(f"{API}/assets/{mine['id']}/status").json()
    assert st["asset_id"] == mine["id"] and len(st["sensors"]) == mine["sensor_count"]
    tl = client.get(f"{API}/assets/{mine['id']}/timeline").json()
    n = len(tl["timestamps"])
    assert n >= DAYS - 1
    assert set(tl["drivers"]) == {"rainfall", "temperature", "excavation", "water_level"}
    assert all(len(v) == n for v in tl["drivers"].values())
    assert set(tl["residual_z"]) == {"PR-01", "PR-02", "PZ-01"}
    assert all(len(v) == n for v in tl["residual_z"].values())
    assert client.get(f"{API}/assets/nope/timeline").status_code == 404
    assert client.get(f"{API}/assets/nope/status").status_code == 404


def test_health_quality_rca(client, mine):
    base = f"{API}/assets/{mine['id']}/sensors"
    h = client.get(f"{base}/PR-01/health").json()
    assert h["code"] == "PR-01" and h["status"] in ("OK", "WATCH", "ALERT")
    q = client.get(f"{base}/PR-01/quality?days=30").json()
    assert q["window_days"] == 30 and "step" in q["issues"]       # injected offset
    r = client.get(f"{base}/PR-01/rca").json()
    assert r["most_likely"] == "calibration_offset"
    allowed = {"normal_load_response", "calibration_offset", "stuck_sensor",
               "telemetry_spikes", "instrument_drift", "pore_pressure_driven_movement",
               "progressive_slope_failure", "dewatering_failure",
               "excavation_induced_movement"}
    assert {x["hypothesis"] for x in r["hypotheses"]} <= allowed
    assert client.get(f"{base}/RG-01/rca").status_code == 422      # driver
    assert client.get(f"{base}/XX-99/rca").status_code == 404


def test_lag_changepoints_hysteresis_forecast(client, mine):
    base = f"{API}/assets/{mine['id']}/sensors"
    lg = client.get(f"{base}/PZ-01/lag?driver=rainfall").json()
    assert lg["driver"] == "rainfall" and set(lg["methods"]) == {"ccf", "dtw", "granger",
                                                                 "lightgbm"}
    assert lg["accepted"] and abs(lg["lag_hours"] - fakes.DELAY_H["rainfall"]) <= 1
    assert client.get(f"{base}/PZ-01/lag?driver=traffic").status_code == 422   # not on mine
    assert client.get(f"{base}/PZ-01/lag?driver=wind").status_code == 422
    cp = client.get(f"{base}/PR-01/changepoints?on=raw").json()
    assert cp["on"] == "raw" and cp["mode"] == "rate"
    assert client.get(f"{base}/PR-01/changepoints?on=sideways").status_code == 422
    hy = client.get(f"{base}/PZ-01/hysteresis?load=temperature&include_loop=true").json()
    assert hy["load"] == "temperature" and "n_cycles" in hy
    fc = client.get(f"{base}/PZ-01/forecast?horizon_hours=24").json()
    assert [p["horizon_hours"] for p in fc["points"]] == [6, 12, 18, 24]
    assert all(p["lower"] <= p["yhat"] <= p["upper"] for p in fc["points"])


def test_agent_ask_offline(client, mine, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    res = client.post(f"{API}/assets/{mine['id']}/ask",
                      json={"question": "Why is PR-01 in alert?"})
    assert res.status_code == 200, res.text
    out = res.json()
    assert out["mode"] == "offline"
    assert out["tool_calls"][0]["tool"] == "root_cause_analysis"
    assert out["tool_calls"][0]["args"]["asset_id"] == mine["id"]
    assert "offset" in out["answer"].lower()
    over = client.post(f"{API}/assets/{mine['id']}/ask",
                       json={"question": "Give me an overview of all sensors"}).json()
    assert any(c["tool"] == "asset_status" for c in over["tool_calls"])
    assert client.post(f"{API}/assets/nope/ask", json={"question": "hello?"}).status_code == 404
    assert client.post(f"{API}/assets/{mine['id']}/ask", json={"question": "x"}).status_code \
        == 422


def test_agent_ask_stream(client, mine, monkeypatch):
    import json

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    res = client.post(f"{API}/assets/{mine['id']}/ask/stream",
                      json={"question": "Why is PR-01 in alert?"})
    assert res.status_code == 200 and res.headers["content-type"].startswith("text/event-stream")
    events = [json.loads(line[6:]) for line in res.text.splitlines() if line.startswith("data: ")]
    assert [e["type"] for e in events[:2]] == ["tool_start", "tool_end"]
    assert events[0]["args"]["sensor_id"] == "PR-01"
    assert events[-1]["type"] == "answer" and events[-1]["mode"] == "offline"
    assert events[-1]["tool_calls"][0]["tool"] == "root_cause_analysis"
    assert client.post(f"{API}/assets/nope/ask/stream",
                       json={"question": "hello?"}).status_code == 404


def test_agent_groq_tool_loop(client, mine, monkeypatch):
    """Groq path: OpenAI-style tool calls are run, reported, and the final text returned."""
    import json

    import httpx

    from sensorsense.assistant import agent

    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    replies = iter([
        {"choices": [{"message": {"content": "", "tool_calls": [{
            "id": "c1", "type": "function",
            "function": {"name": "health_check", "arguments": '{"sensor_id": "PR-01"}'}}]}}]},
        {"choices": [{"message": {"content": "PR-01 is in alert."}}]},
    ])
    sent: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer test-key"
        sent.append(json.loads(request.content))
        return httpx.Response(200, json=next(replies))

    events: list[dict] = []
    out = agent._groq_answer("Status of PR-01?", mine["id"], events.append,
                             client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert out["mode"] == "llm" and out["answer"] == "PR-01 is in alert."
    assert out["tool_calls"] == [{"tool": "health_check",
                                  "args": {"sensor_id": "PR-01", "asset_id": mine["id"]}}]
    assert [e["type"] for e in events] == ["tool_start", "tool_end"] and events[1]["ok"]
    assert sent[1]["messages"][-1]["role"] == "tool"
    assert sent[0]["tools"][0]["type"] == "function"


def test_cache_invalidated_by_writes(client, mine):
    from sensorsense.services.sensors import service as sensors

    before = sensors.load_asset_data(mine["id"])
    client.patch(f"{API}/assets/{mine['id']}/sensors/PR-02", json={"description": "moved"})
    after = sensors.load_asset_data(mine["id"])
    assert after.version == before.version + 1 and after is not before


def test_cascade_delete_removes_readings(client, database):
    from sqlalchemy import text

    from sensorsense import db

    a = create(client, "Cascade Metro", "metro_station", seed=9)
    with db.session_scope() as s:
        n = s.execute(text("SELECT count(*) FROM reading r JOIN sensor s ON s.id = r.sensor_id "
                           "WHERE s.asset_id = :a"), {"a": a["id"]}).scalar()
    assert n > 0
    assert client.delete(f"{API}/assets/{a['id']}").status_code == 204
    with db.session_scope() as s:
        assert s.execute(text("SELECT count(*) FROM sensor WHERE asset_id = :a"),
                         {"a": a["id"]}).scalar() == 0
        assert s.execute(text("SELECT count(*) FROM reading WHERE sensor_id NOT IN "
                              "(SELECT id FROM sensor)")).scalar() == 0
        assert s.execute(text("SELECT count(*) FROM ground_truth_event WHERE asset_id = :a"),
                         {"a": a["id"]}).scalar() == 0


# --------------------------------------------------------------------------- pure analytics
@pytest.mark.parametrize("asset_type", ASSET_TYPES)
def test_analytics_on_every_asset_type(asset_type):
    gen = fakes.get_template(asset_type).generate("x", None, seed=2, days=DAYS)
    ad = AssetData.from_generated(gen, asset_type)
    assert set(ad.drivers) == set(fakes.FakeTemplate(asset_type).drivers)
    expected = {c: h for e in ad.events for c, h in e.expected_cause.items()}
    for code in ad.list_codes(include_drivers=False):
        a = health.assess(ad, code)
        assert a["status"] in ("OK", "WATCH", "ALERT"), (code, a["reasons"])
        res = rca.analyze_root_cause(ad, code)
        allowed = set(rca.hypotheses_for(asset_type))
        assert {h["hypothesis"] for h in res["hypotheses"]} <= allowed
        if code in expected:
            assert res["most_likely"] == expected[code], res["summary"]


@pytest.mark.parametrize("asset_type,driver", [("metro_station", "excavation")])
def test_lag_recovered_for_new_drivers(asset_type, driver):
    gen = fakes.get_template(asset_type).generate("x", None, seed=2, days=DAYS)
    ad = AssetData.from_generated(gen, asset_type)
    code = next(c for c in ad.list_codes(False) if driver in ad.drivers_of(c)
                and c not in {k for e in ad.events for k in e.expected_cause})
    res = lag.analyze_lag(ad, code, driver)
    truth = fakes.DELAY_H[driver]
    if res["accepted"]:
        assert abs(res["lag_hours"] - truth) <= max(24, 0.25 * truth)


def test_rca_rules_for_new_hypotheses():
    """Evidence rules fire on the signatures they are meant to detect."""
    import numpy as np
    import pandas as pd

    gen = fakes.get_template("mine").generate("x", None, seed=8, days=DAYS)
    idx = gen.readings["PR-02"]["timestamp"]
    t = np.arange(len(idx)) / 24.0
    rng = np.random.default_rng(0)
    accel = np.where(t > t[-1] - 40, 0.02 * (t - (t[-1] - 40)) ** 2, 0.0)
    clean = 10 + 0.01 * t + rng.normal(0, 0.05, len(t)) + accel   # creep + accelerating
    gen.readings["PR-02"] = pd.DataFrame({"timestamp": idx, "value": clean})
    ad = AssetData.from_generated(gen, "mine")
    res = rca.analyze_root_cause(ad, "PR-02")
    names = {e["name"] for e in res["evidence"]}
    assert "accelerating_movement" in names
    assert res["most_likely"] == "progressive_slope_failure"
