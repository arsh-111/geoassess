"""CRUD and error cases for every endpoint, on a temporary SQLite DB with fake templates."""

from __future__ import annotations

import pytest

from .conftest import API, create


@pytest.fixture(scope="module")
def dam(client):
    return create(client, "Test Dam", "dam", seed=3)


def problem(res, status: int) -> dict:
    assert res.status_code == status, res.text
    assert res.headers["content-type"].startswith("application/problem+json")
    body = res.json()
    assert body["status"] == status and body["title"]
    return body


# --------------------------------------------------------------------------- catalog
def test_catalog(client):
    types = client.get(f"{API}/asset-types").json()
    assert [t["type"] for t in types] == ["dam", "mine", "lake", "metro_station", "airport",
                                          "tailings"]
    kinds = client.get(f"{API}/sensor-kinds").json()
    assert {"piezometer", "rain_gauge", "prism"} <= {k["kind"] for k in kinds}
    metro = {k["kind"] for k in client.get(f"{API}/sensor-kinds?asset_type=metro_station").json()}
    assert "rain_gauge" not in metro and "convergence" in metro
    problem(client.get(f"{API}/sensor-kinds?asset_type=castle"), 422)


# --------------------------------------------------------------------------- assets
def test_create_and_get_asset(client, dam):
    assert dam["id"] == "test-dam" and dam["type"] == "dam"
    assert dam["drivers"] == {"rainfall": "RG-01", "water_level": "WL-01",
                              "temperature": "AT-01"}
    assert dam["sensor_count"] == 7 and dam["data_start"] and dam["data_end"]
    assert dam["extent"]["east"][0] < dam["extent"]["east"][1]
    assert sum(dam["status_counts"].values()) == 7
    got = client.get(f"{API}/assets/test-dam").json()
    assert got["id"] == "test-dam"


def test_list_filter_and_search(client, dam):
    page = client.get(f"{API}/assets").json()
    assert page["total"] == len(page["items"]) >= 1
    assert client.get(f"{API}/assets?type=mine").json()["total"] == 0
    assert client.get(f"{API}/assets?q=test").json()["total"] >= 1
    problem(client.get(f"{API}/assets?type=castle"), 422)


def test_asset_errors(client, dam):
    problem(client.get(f"{API}/assets/nope"), 404)
    problem(client.post(f"{API}/assets", json={"name": "Test Dam", "type": "dam"}), 409)
    body = problem(client.post(f"{API}/assets", json={"name": "", "type": "dam"}), 422)
    assert "name" in body["detail"]
    problem(client.post(f"{API}/assets", json={"name": "X", "type": "castle"}), 422)
    problem(client.patch(f"{API}/assets/nope", json={"name": "Y"}), 404)
    problem(client.delete(f"{API}/assets/nope"), 404)
    problem(client.get(f"{API}/assets/nope/model"), 404)


def test_patch_asset_updates_model_origin(client, dam):
    res = client.patch(f"{API}/assets/test-dam",
                       json={"description": "edited",
                             "location": {"longitude": 11.0, "latitude": 46.0, "height": 5}})
    assert res.status_code == 200 and res.json()["description"] == "edited"
    model = client.get(f"{API}/assets/test-dam/model").json()
    assert model["site"]["origin"]["longitude"] == 11.0
    assert model["elements"]


def test_asset_without_demo_data(client):
    a = create(client, "Empty Site", "airport", with_demo_data=False)
    assert a["sensor_count"] == 0 and a["overall_status"] == "UNKNOWN"
    assert a["data_start"] is None
    assert client.get(f"{API}/assets/{a['id']}/model").status_code == 200
    # simulating needs drivers; manual sensors work
    res = client.post(f"{API}/assets/{a['id']}/sensors",
                      json={"kind": "settlement_point",
                            "position": {"east": 0, "north": 0, "up": 0}})
    problem(res, 422)
    res = client.post(f"{API}/assets/{a['id']}/sensors",
                      json={"kind": "settlement_point", "data_source": "manual",
                            "position": {"east": 0, "north": 0, "up": 0}})
    assert res.status_code == 201 and res.json()["code"] == "ST-01"
    assert res.json()["status"] == "UNKNOWN"
    assert client.delete(f"{API}/assets/{a['id']}").status_code == 204
    problem(client.get(f"{API}/assets/{a['id']}"), 404)


# --------------------------------------------------------------------------- sensors
def test_list_and_get_sensors(client, dam):
    rows = client.get(f"{API}/assets/test-dam/sensors").json()
    assert {r["code"] for r in rows} >= {"RG-01", "PZ-01", "SW-01"}
    pz = client.get(f"{API}/assets/test-dam/sensors/pz-01").json()   # case-insensitive
    assert pz["code"] == "PZ-01" and pz["latest_value"] is not None
    assert pz["status"] in ("OK", "WATCH", "ALERT")
    problem(client.get(f"{API}/assets/test-dam/sensors/XX-99"), 404)
    problem(client.get(f"{API}/assets/nope/sensors"), 404)


def test_create_simulated_sensor_autocode(client, dam):
    res = client.post(f"{API}/assets/test-dam/sensors",
                      json={"kind": "piezometer", "description": "new",
                            "position": {"east": 5, "north": -22, "up": -11}, "zone": "core"})
    assert res.status_code == 201, res.text
    s = res.json()
    assert s["code"] == "PZ-03" and s["drivers"] == ["rainfall", "water_level"]
    series = client.get(f"{API}/assets/test-dam/sensors/PZ-03/readings?freq=D").json()
    assert len(series["values"]) > 400


def test_sensor_errors(client, dam):
    pos = {"east": 0, "north": 0, "up": 0}
    problem(client.post(f"{API}/assets/test-dam/sensors",
                        json={"code": "PZ-01", "kind": "piezometer", "position": pos}), 409)
    problem(client.post(f"{API}/assets/test-dam/sensors",
                        json={"kind": "laser", "position": pos}), 422)
    problem(client.post(f"{API}/assets/test-dam/sensors",
                        json={"code": "bad", "kind": "piezometer", "position": pos}), 422)
    problem(client.post(f"{API}/assets/test-dam/sensors",
                        json={"kind": "piezometer", "drivers": ["traffic"], "position": pos}),
            422)
    problem(client.post(f"{API}/assets/test-dam/sensors",
                        json={"kind": "rain_gauge", "data_source": "manual",
                              "position": pos}), 409)
    problem(client.post(f"{API}/assets/nope/sensors",
                        json={"kind": "piezometer", "position": pos}), 404)
    problem(client.patch(f"{API}/assets/test-dam/sensors/XX-99", json={"zone": "a"}), 404)
    problem(client.delete(f"{API}/assets/test-dam/sensors/XX-99"), 404)


def test_update_sensor(client, dam):
    res = client.patch(f"{API}/assets/test-dam/sensors/PZ-02",
                       json={"alert_level": 1000.0, "zone": "core-b", "drivers": ["rainfall"]})
    assert res.status_code == 200
    body = res.json()
    assert body["alert_level"] == 1000.0 and body["zone"] == "core-b"
    assert body["drivers"] == ["rainfall"]
    problem(client.patch(f"{API}/assets/test-dam/sensors/PZ-02",
                         json={"drivers": ["traffic"]}), 422)


def test_delete_driver_in_use_is_409(client, dam):
    body = problem(client.delete(f"{API}/assets/test-dam/sensors/RG-01"), 409)
    assert "rainfall" in body["detail"] and "PZ-01" in body["detail"]


def test_delete_sensor_and_unused_driver(client):
    a = create(client, "Small Lake", "lake", seed=5)
    aid = a["id"]
    assert client.delete(f"{API}/assets/{aid}/sensors/IN-01").status_code == 204
    problem(client.get(f"{API}/assets/{aid}/sensors/IN-01"), 404)
    # AT-01 (temperature) is used by nobody once the remaining sensors drop it
    for code in ("SP-01",):
        client.patch(f"{API}/assets/{aid}/sensors/{code}", json={"drivers": ["rainfall"]})
    assert client.delete(f"{API}/assets/{aid}/sensors/AT-01").status_code == 204
    assert client.delete(f"{API}/assets/{aid}").status_code == 204


# --------------------------------------------------------------------------- readings
def test_readings_resampling_and_window(client, dam):
    url = f"{API}/assets/test-dam/sensors/PZ-01/readings"
    daily = client.get(url).json()
    assert daily["freq"] == "D" and daily["unit"] == "kPa"
    assert len(daily["expected"]) == len(daily["values"])
    hourly = client.get(url + "?freq=h&start=2026-09-01T00:00:00Z&end=2026-09-02T00:00:00Z")
    assert hourly.status_code == 200 and len(hourly.json()["values"]) == 25
    assert hourly.json()["expected"] is None
    problem(client.get(url + "?freq=weekly"), 422)
    problem(client.get(url + "?start=yesterday-ish"), 422)
    problem(client.get(f"{API}/assets/test-dam/sensors/XX-99/readings"), 404)


def test_ingest_upserts_and_invalidates(client, dam):
    url = f"{API}/assets/test-dam/sensors/PZ-01/readings"
    version_before = client.get(f"{API}/assets/test-dam/status").json()
    batch = {"readings": [{"timestamp": "2030-01-01T00:00:00Z", "value": 1.5},
                          {"timestamp": "2030-01-01T01:00:00Z", "value": 2.5}]}
    assert client.post(url, json=batch).json() == {"inserted": 2, "updated": 0}
    batch["readings"][0]["value"] = 9.0
    assert client.post(url, json=batch).json() == {"inserted": 0, "updated": 2}
    pz = client.get(f"{API}/assets/test-dam/sensors/PZ-01").json()
    assert pz["latest_value"] == 2.5 and pz["latest_timestamp"].startswith("2030-01-01T01")
    problem(client.post(url, json={"readings": []}), 422)
    problem(client.post(url, json={"readings": [{"timestamp": "x", "value": 1}]}), 422)
    assert version_before["asset_id"] == "test-dam"


def test_validation_errors_are_problem_json(client):
    body = problem(client.post(f"{API}/assets", content=b"not json",
                               headers={"content-type": "application/json"}), 422)
    assert body["errors"]
