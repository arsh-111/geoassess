"""Time-of-failure endpoint and the TARP ``tof`` trigger through the API (wiring; the
prediction itself is tested in tests/unit/analytics/test_tof.py)."""

from __future__ import annotations

import pytest

from sensorsense.assistant.tools import run_tool

from .conftest import API, create


@pytest.fixture(scope="module")
def mine(client):
    return create(client, "ToF Mine", "mine", seed=5)


def test_time_of_failure_now_and_hindcast(client, mine):
    url = f"{API}/assets/{mine['id']}/sensors/PR-01/tof"
    r = client.get(url)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["sensor_code"] == "PR-01" and len(body["caveats"]) >= 4
    assert [w["window_days"] for w in body["windows"]] == [7.0, 14.0, 30.0]
    assert all(w["status"] in ("accelerating", "not_accelerating") for w in body["windows"])
    early = client.get(url, params={"at": "2000-01-01"}).json()
    assert early["as_of"] is None
    assert all(w["status"] == "insufficient_data" for w in early["windows"])
    assert client.get(url, params={"at": "not a date"}).status_code == 422
    assert client.get(f"{API}/assets/{mine['id']}/sensors/NOPE-9/tof").status_code == 404


def test_tarp_plan_accepts_tof_trigger_only_as_upper_bound(client, mine):
    url = f"{API}/assets/{mine['id']}/sensors/PR-01/tarp"
    trig = {"kind": "tof", "operator": "<=", "threshold": 10, "window_days": 14,
            "persistence_hours": 12}
    plan = {"levels": [{"name": "Green", "rank": 0},
                       {"name": "Black", "rank": 3, "triggers": [trig]}]}
    assert client.put(url, json=plan).status_code == 200
    st = client.get(url + "/status")
    assert st.status_code == 200 and st.json()["level"] in ("Green", "Black")
    assert client.get(url).json()["levels"][1]["triggers"][0]["kind"] == "tof"
    bad = {"levels": [{"name": "Green", "rank": 0},
                      {"name": "Black", "rank": 3, "triggers": [{**trig, "operator": ">="}]}]}
    assert client.put(url, json=bad).status_code == 422
    no_window = {**trig}
    no_window.pop("window_days")
    bad["levels"][1]["triggers"] = [no_window]
    assert client.put(url, json=bad).status_code == 422


def test_assistant_tool_reports_caveats(client, mine):
    r = run_tool("time_of_failure", {"asset_id": mine["id"], "sensor_id": "PR-01"})
    assert r["sensor_code"] == "PR-01" and r["caveats"] and "series" not in r
