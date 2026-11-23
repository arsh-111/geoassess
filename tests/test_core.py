"""Tool layer, API, agent routing and BIM model."""

import pytest
from fastapi.testclient import TestClient

from sensorsense import agent, data, tools
from sensorsense.api import app
from sensorsense.bim import build_bim_model, ifc_guid
from sensorsense.rag import KnowledgeBase

client = TestClient(app)


def test_rag_retrieves_relevant_doc():
    res = KnowledgeBase().search("what causes a slow rise in pore pressure drift")
    assert res and res[0]["source"] == "piezometer_guide.md"


def test_run_tool_rejects_unknown_tool_and_sensor():
    assert "error" in tools.run_tool("rm_rf", {})
    assert "error" in tools.run_tool("health_check", {"sensor_id": "XX-99"})


def test_tools_reject_driver_where_a_response_is_needed():
    assert "driver" in tools.run_tool("root_cause_analysis", {"sensor_id": "RL-01"})["error"]
    assert "error" in tools.run_tool("analyze_lag", {"sensor_id": "PZ-01", "driver": "wind"})


def test_fleet_status_counts():
    fleet = tools.fleet_status()
    assert sum(fleet["counts"].values()) == len(data.list_sensor_ids())
    assert fleet["counts"]["ALERT"] >= 1


def test_api_endpoints():
    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/sensors/XX-99/health").status_code == 404
    assert client.get("/sensors/PZ-03/rca").json()["most_likely"] == "drain_blockage"
    series = client.get("/sensors/PZ-03/series?freq=D").json()
    assert len(series["values"]) == len(series["expected"]) > 700
    assert client.get("/sensors/PZ-03/changepoints?on=sideways").status_code == 422
    assert client.get("/viewer/").status_code == 200
    assert "instruments" in client.get("/bim/model").json()


def test_agent_offline_routes_rca(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    out = agent.answer("Why is PZ-03 in alert?")
    assert out["mode"] == "offline"
    assert out["tool_calls"][0]["tool"] == "root_cause_analysis"
    assert "drain" in out["answer"].lower()


def test_agent_offline_routes_lag(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    out = agent.answer("How long does SM-02 lag rainfall?")
    assert out["tool_calls"][0] == {"tool": "analyze_lag",
                                   "args": {"sensor_id": "SM-02", "driver": "rainfall"}}
    assert "20 h" in out["answer"]


def test_agent_offline_fleet_overview(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    out = agent.answer("Give me an overview of all sensors")
    assert out["tool_calls"][0]["tool"] == "fleet_status"
    assert "ALERT" in out["answer"]


def test_ifc_guid_is_deterministic_ifc_format():
    g = ifc_guid("embankment")
    assert g == ifc_guid("embankment") != ifc_guid("core")
    assert len(g) == 22 and g[0] in "0123"


def test_bim_model_is_consistent():
    model = build_bim_model()
    assert {i["id"] for i in model["instruments"]} == set(data.list_sensor_ids())
    element_ids = {e["id"] for e in model["elements"]}
    for inst in model["instruments"]:
        assert inst["host_element"] in element_ids | {"foundation"}
    for el in model["elements"]:
        n_vertices = len(el["mesh"]["positions"]) // 3
        assert len(el["mesh"]["indices"]) % 3 == 0
        assert max(el["mesh"]["indices"]) < n_vertices


@pytest.mark.parametrize("sid", ["PZ-03", "IN-02"])
def test_hysteresis_and_changepoint_tools_return_data(sid):
    assert "metrics" in tools.analyze_hysteresis(sid)
    assert tools.detect_changepoints(sid)["changepoints"]
