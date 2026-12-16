"""v0.4 endpoints: synthesis, alert timeline + acknowledgements, behaviour, model library,
external models, static model files, ground-truth onsets, cache invalidation, evaluator."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import inspect

from sensorsense import db
from sensorsense.contracts import schemas as s
from sensorsense.services.analytics import alerts
from sensorsense.services.analytics import service as analytics
from sensorsense.services.assets import library
from sensorsense.services.assets import service as assets
from sensorsense.services.gateway.scheduler import Evaluator
from sensorsense.services.sensors import service as sensors

from . import fakes
from .conftest import API, create

PROBLEM = "application/problem+json"


def problem(res, status: int) -> dict:
    assert res.status_code == status, res.text
    assert res.headers["content-type"].startswith(PROBLEM)
    body = res.json()
    assert body["status"] == status and body["title"]
    return body


@pytest.fixture(scope="module")
def models_dir(tmp_path_factory):
    root = tmp_path_factory.mktemp("external_models")
    fakes.write_library_files(root)
    (root.parent / "secret.txt").write_text("do not serve", encoding="utf-8")
    library.set_provider(fakes.FakeLibrary)
    library.set_models_dir(root)
    yield root
    library.set_provider(None)
    library.set_models_dir(None)


@pytest.fixture(scope="module")
def metro(client):
    return create(client, "Round2 Metro", "metro_station", seed=5)


@pytest.fixture(scope="module")
def dam(client):
    return create(client, "Round2 Dam", "dam", seed=6)


# --------------------------------------------------------------------------- schema
def test_migration_created_new_tables(database):
    insp = inspect(db.get_engine())
    tables = set(insp.get_table_names())
    assert {"alert_ack", "external_model"} <= tables
    assert "sensor_onsets" in {c["name"] for c in insp.get_columns("ground_truth_event")}


def test_ground_truth_sensor_onsets_persisted(client, dam):
    events = assets.ground_truth(dam["id"])
    assert len(events) == 1
    ev = events[0]
    assert ev["sensor_onsets"] and set(ev["sensor_onsets"]) == set(ev["expected"])
    assert all(t.tzinfo is not None for t in ev["sensor_onsets"].values())
    ad = sensors.load_asset_data(dam["id"])
    assert [e.event_id for e in ad.events] == ["EV-OFFSET"]


# --------------------------------------------------------------------------- model library
def test_model_library(client, models_dir):
    res = client.get(f"{API}/model-library")
    assert res.status_code == 200
    items = {m["id"]: m for m in res.json()}
    assert set(items) == {"fake-crane", "fake-city", "fake-missing"}
    assert items["fake-crane"]["available"] and items["fake-city"]["available"]
    assert not items["fake-missing"]["available"]
    assert [s.LibraryModel(**m) for m in items.values()]
    only = client.get(f"{API}/model-library", params={"asset_type": "airport"}).json()
    assert [m["id"] for m in only] == ["fake-city"]
    problem(client.get(f"{API}/model-library", params={"asset_type": "castle"}), 422)


def test_model_library_without_provider(client, models_dir, monkeypatch):
    monkeypatch.setenv("SENSORSENSE_MODEL_LIBRARY_PROVIDER", "no.such.module")
    library.set_provider(None)
    try:
        assert client.get(f"{API}/model-library").json() == []
    finally:
        library.set_provider(fakes.FakeLibrary)


# --------------------------------------------------------------------------- external models
def test_external_model_crud(client, metro, models_dir):
    url = f"{API}/assets/{metro['id']}/external-models"
    body = {"library_id": "fake-crane", "position": {"east": 10, "north": -5, "up": 0},
            "heading_deg": 450, "scale": 2.0}
    res = client.post(url, json=body)
    assert res.status_code == 201, res.text
    placed = res.json()
    assert placed["id"].startswith("xm-") and placed["url"] == "/static/models/crane.glb"
    assert placed["heading_deg"] == 90 and placed["scale"] == 2.0
    assert placed["licence"] == "CC0-1.0" and placed["attribution"] == "Test author"
    tiles = client.post(url, json={"library_id": "fake-city",
                                   "position": {"east": 0, "north": 0, "up": 0}}).json()
    assert tiles["format"] == "3dtiles" and tiles["url"] == "/static/models/city/tileset.json"

    model = client.get(f"{API}/assets/{metro['id']}/model").json()
    assert {m["id"] for m in model["external_models"]} == {placed["id"], tiles["id"]}

    f = client.get(placed["url"])
    assert f.status_code == 200 and f.headers["content-type"] == "model/gltf-binary"
    assert f.content.startswith(b"glTF")
    t = client.get(tiles["url"])
    assert t.status_code == 200 and t.json()["asset"]["version"] == "1.1"

    res = client.delete(f"{url}/{placed['id']}")
    assert res.status_code == 204 and res.content == b""
    problem(client.delete(f"{url}/{placed['id']}"), 404)
    model = client.get(f"{API}/assets/{metro['id']}/model").json()
    assert [m["id"] for m in model["external_models"]] == [tiles["id"]]


def test_external_model_errors(client, metro, models_dir):
    url = f"{API}/assets/{metro['id']}/external-models"
    pos = {"east": 0, "north": 0, "up": 0}
    assert "not downloaded" in problem(
        client.post(url, json={"library_id": "fake-missing", "position": pos}), 409)["detail"]
    assert "unknown library model" in problem(
        client.post(url, json={"library_id": "nope", "position": pos}), 422)["detail"]
    problem(client.post(url, json={"library_id": "fake-crane", "position": pos,
                                   "scale": 0}), 422)
    problem(client.post(url, json={"library_id": "fake-crane"}), 422)
    problem(client.post(url, json={"library_id": "fake-crane", "position": pos,
                                   "extra": 1}), 422)
    problem(client.post(f"{API}/assets/nope-404/external-models",
                        json={"library_id": "fake-crane", "position": pos}), 404)
    problem(client.delete(f"{API}/assets/nope-404/external-models/xm-1"), 404)
    problem(client.delete(f"{url}/xm-doesnotexist"), 404)


def test_external_models_deleted_with_asset(client, models_dir):
    a = create(client, "Doomed Mine", "mine", seed=2, with_demo_data=False)
    res = client.post(f"{API}/assets/{a['id']}/external-models",
                      json={"library_id": "fake-crane",
                            "position": {"east": 0, "north": 0, "up": 0}})
    assert res.status_code == 201
    assert client.delete(f"{API}/assets/{a['id']}").status_code == 204
    with db.session_scope() as session:
        from sensorsense.db.models import ExternalModelRow

        assert session.get(ExternalModelRow, res.json()["id"]) is None


@pytest.mark.parametrize("path", ["../secret.txt", "..%2Fsecret.txt", "%2e%2e/secret.txt",
                                  "city/../../secret.txt", "nothing.glb", "", "city",
                                  "..\\secret.txt"])
def test_static_models_path_traversal(client, models_dir, path):
    res = client.get(f"/static/models/{path}")
    assert b"do not serve" not in res.content
    if res.url.path.startswith("/static/models/"):   # (the client may normalise ../ away)
        problem(res, 404)


# --------------------------------------------------------------------------- alerts
@pytest.fixture()
def placeholders(monkeypatch):
    """Inject the fake analytics doubles (tests/backend/fakes.py: deterministic episodes from
    the residual z, composed synthesis, empty behaviour) in place of ml-engineer's modules."""
    from sensorsense.services.analytics import ml

    monkeypatch.setattr(ml, "entry", fakes.fake_ml_entry)
    sensors.clear_cache()
    yield
    sensors.clear_cache()


@pytest.fixture(scope="module")
def real_lake(client):
    """Small asset used only by the real-analytics tests (no fake results cached for it)."""
    return create(client, "Real Lake", "lake", seed=4)


def test_real_alert_history_and_ack(client, real_lake):
    """End to end on sensorsense.analytics.alerts.alert_history (no doubles)."""
    from sensorsense.analytics import alerts as real_alerts
    from sensorsense.services.analytics import ml

    assert ml.entry("alerts", "alert_history") is real_alerts.alert_history
    sensors.clear_cache()
    url = f"{API}/assets/{real_lake['id']}/alerts"
    res = client.get(url)
    assert res.status_code == 200, res.text
    tl = s.AlertTimeline(**res.json())
    assert [e.event_id for e in tl.events] == ["EV-OFFSET"]
    assert tl.episodes, "the injected +8 step must produce at least one real alert episode"
    assert not any("fake:" in r for e in tl.episodes for r in e.reasons)
    target = tl.events[0].sensors[0]
    mine = [e for e in tl.episodes if e.sensor_code == target]
    assert mine and max(e.end or tl.end for e in mine) >= tl.events[0].start
    ep = mine[-1]
    res = client.post(f"{url}/{ep.id}/ack", json={"acknowledged_by": "real.test"})
    assert res.status_code == 200, res.text
    assert res.json()["acknowledged"] and res.json()["acknowledged_by"] == "real.test"
    sensors.clear_cache()
    again = {e["id"]: e for e in client.get(url).json()["episodes"]}
    assert again[ep.id]["acknowledged"]                  # stable ids across recomputation


def test_missing_analytics_module_is_503(client, real_lake, monkeypatch):
    from sensorsense.services.analytics import ml

    monkeypatch.setattr(ml, "entry", lambda module, name: None)
    sensors.clear_cache()
    try:
        body = problem(client.get(f"{API}/assets/{real_lake['id']}/sensors/IN-01/synthesis"),
                       503)
        assert "sensorsense.analytics.synthesis.synthesize" in body["detail"]
    finally:
        monkeypatch.undo()
        sensors.clear_cache()


def test_alert_timeline_and_ack(client, dam, placeholders):
    url = f"{API}/assets/{dam['id']}/alerts"
    res = client.get(url)
    assert res.status_code == 200, res.text
    tl = s.AlertTimeline(**res.json())
    assert tl.asset_id == dam["id"] and tl.start <= tl.end
    assert [e.event_id for e in tl.events] == ["EV-OFFSET"]
    target = tl.events[0].sensors[0]
    mine = [e for e in tl.episodes if e.sensor_code == target]
    assert mine, "the injected +8 step must produce an alert episode"
    ep = mine[-1]
    assert not ep.acknowledged and ep.start >= tl.events[0].start - timedelta(days=7)

    res = client.post(f"{url}/{ep.id}/ack", json={"acknowledged_by": "  j.doe ",
                                                  "note": "checked on site"})
    assert res.status_code == 200, res.text
    acked = res.json()
    assert acked["id"] == ep.id and acked["acknowledged"]
    assert acked["acknowledged_by"] == "j.doe" and acked["acknowledged_at"]
    assert acked["acknowledgement_note"] == "checked on site"
    sensors.clear_cache()                               # survives recomputation
    again = {e["id"]: e for e in client.get(url).json()["episodes"]}
    assert again[ep.id]["acknowledged"] and again[ep.id]["acknowledged_by"] == "j.doe"
    assert again[ep.id]["acknowledgement_note"] == "checked on site"
    res = client.post(f"{url}/{ep.id}/ack", json={"acknowledged_by": "ops"})
    assert res.status_code == 200 and res.json()["acknowledged_by"] == "ops"
    assert res.json()["acknowledgement_note"] is None              # empty note -> None

    problem(client.post(f"{url}/al-unknown/ack", json={"acknowledged_by": "x"}), 404)
    problem(client.post(f"{url}/{ep.id}/ack", json={}), 422)
    problem(client.post(f"{url}/{ep.id}/ack", json={"acknowledged_by": ""}), 422)
    problem(client.post(f"{API}/assets/nope-404/alerts/{ep.id}/ack",
                        json={"acknowledged_by": "x"}), 404)


def test_alert_timeline_window(client, dam, placeholders):
    url = f"{API}/assets/{dam['id']}/alerts"
    full = client.get(url).json()
    end = datetime.fromisoformat(full["end"])
    since = (end - timedelta(days=10)).isoformat()
    part = client.get(url, params={"since": since}).json()
    assert datetime.fromisoformat(part["start"]) == datetime.fromisoformat(since)
    for e in part["episodes"]:
        assert e["end"] is None or datetime.fromisoformat(e["end"]) >= \
            datetime.fromisoformat(since)
    assert part["events"] == []                          # the step is 30 days before the end
    early = client.get(url, params={"until": full["start"]}).json()
    assert all(datetime.fromisoformat(e["start"]) <= datetime.fromisoformat(full["start"])
               for e in early["episodes"])
    problem(client.get(url, params={"since": "yesterday-ish"}), 422)
    problem(client.get(url, params={"since": "2026-02-01", "until": "2026-01-01"}), 422)
    problem(client.get(f"{API}/assets/nope-404/alerts"), 404)


def test_alerts_without_ground_truth(client):
    a = create(client, "Empty Lake", "lake", seed=3, with_demo_data=False)
    tl = client.get(f"{API}/assets/{a['id']}/alerts").json()
    assert tl["episodes"] == [] and tl["events"] == []
    b = client.get(f"{API}/assets/{a['id']}/behaviour")
    assert b.status_code == 200, b.text


def test_alerts_with_installed_analytics(client, metro):
    """Real installed analytics on the metro asset: the contract shape holds."""
    res = client.get(f"{API}/assets/{metro['id']}/alerts")
    assert res.status_code == 200, res.text
    s.AlertTimeline(**res.json())


# --------------------------------------------------------------------------- behaviour
def test_behaviour(client, metro):
    url = f"{API}/assets/{metro['id']}/behaviour"
    res = client.get(url)
    assert res.status_code == 200, res.text
    b = s.BehaviourAssessment(**res.json())
    assert b.asset_id == metro["id"] and b.window_days == 14
    assert b.model_health.reference_start <= b.model_health.reference_end
    assert client.get(url, params={"window_days": 7}).json()["window_days"] == 7
    problem(client.get(url, params={"window_days": 1}), 422)
    problem(client.get(url, params={"window_days": "abc"}), 422)
    problem(client.get(f"{API}/assets/nope-404/behaviour"), 404)


# --------------------------------------------------------------------------- synthesis
def test_synthesis(client, dam, placeholders):
    base = f"{API}/assets/{dam['id']}/sensors"
    res = client.get(f"{base}/PZ-02/synthesis")
    assert res.status_code == 200, res.text
    syn = s.AnalysisSynthesis(**res.json())
    assert syn.code == "PZ-02" and syn.confidence in ("high", "medium", "low")
    assert set(syn.lag) <= {"rainfall", "water_level", "temperature"}
    assert {c.check for c in syn.checks} >= {"lag_vs_hysteresis_phase"}
    problem(client.get(f"{base}/RG-01/synthesis"), 422)          # driver instrument
    problem(client.get(f"{base}/XX-99/synthesis"), 404)
    problem(client.get(f"{base}/bad/synthesis"), 404)
    problem(client.get(f"{API}/assets/nope-404/sensors/PZ-02/synthesis"), 404)


def test_synthesis_with_installed_analytics(client, metro):
    """End to end on the real sensorsense.analytics.synthesis.synthesize (no doubles)."""
    res = client.get(f"{API}/assets/{metro['id']}/sensors/ST-01/synthesis")
    assert res.status_code == 200, res.text
    syn = s.AnalysisSynthesis(**res.json())
    assert syn.code == "ST-01" and syn.checks and "fake:" not in syn.summary


# --------------------------------------------------------------------------- caches
def test_writes_invalidate_cached_analyses(client, metro, placeholders):
    aid = metro["id"]
    client.get(f"{API}/assets/{aid}/alerts")
    ad1 = sensors.load_asset_data(aid)
    assert ("alerts",) in ad1._memo
    t = datetime.now(UTC).replace(microsecond=0).isoformat()
    res = client.post(f"{API}/assets/{aid}/sensors/ST-01/readings",
                      json={"readings": [{"timestamp": t, "value": 50.0}]})
    assert res.status_code == 200
    ad2 = sensors.load_asset_data(aid)
    assert ad2.version > ad1.version and ("alerts",) not in ad2._memo


# --------------------------------------------------------------------------- evaluator
def test_evaluator_run_once(client, dam, placeholders):
    ev = Evaluator(interval=3600, initial_delay=0)
    first = ev.run_once()
    assert dam["id"] in first["assets"] and first["new"] == {}
    assert first["assets"][dam["id"]]["active_alert_episodes"] >= 0
    ev.seen[dam["id"]] = set()                       # pretend nothing was active before
    second = ev.run_once()
    active = alerts.evaluate_asset(dam["id"])["active_alert_episodes"]
    assert second["new"].get(dam["id"], []) == sorted(active)
    with db.session_scope() as session:
        from sensorsense.services.assets import repository as repo

        assert '"assets"' in repo.get_meta(session, "evaluator_last_run")


def test_evaluator_thread_starts_and_stops(database):
    ev = Evaluator(interval=3600, initial_delay=3600).start()
    assert ev._thread is not None and ev._thread.is_alive()
    ev.stop(timeout=5)
    assert not ev._thread.is_alive()


# --------------------------------------------------------------------------- agent tools
def test_round2_tools(client, dam):
    from sensorsense.assistant import tools

    r = tools.run_tool("alert_history", {"asset_id": dam["id"]})
    assert "error" not in r and r["asset_id"] == dam["id"] and len(r["episodes"]) <= 30
    b = tools.run_tool("behaviour_assessment", {"asset_id": dam["id"]})
    assert "error" not in b and "model_health" in b
    syn = tools.run_tool("analysis_synthesis", {"asset_id": dam["id"], "sensor_id": "PZ-01"})
    assert "error" not in syn and syn["confidence"] in ("high", "medium", "low")
    assert "error" in tools.run_tool("analysis_synthesis", {"asset_id": dam["id"],
                                                            "sensor_id": "RG-01"})
    assert "error" in tools.run_tool("behaviour_assessment", {"asset_id": dam["id"],
                                                              "window_days": 1})
    assert "error" in tools.run_tool("alert_history", {"asset_id": "nope-404"})


def test_slow_results_persist_across_restarts(client, metro, monkeypatch):
    from sensorsense.services.analytics import ml

    url = f"{API}/assets/{metro['id']}/behaviour"
    first = client.get(url).json()
    sensors.clear_cache()                               # as after a restart
    calls = []
    monkeypatch.setattr(ml, "entry", lambda *a: calls.append(a))   # -> 503 if called
    assert client.get(url).json()["windows"] == first["windows"]
    assert calls == []
    monkeypatch.undo()
    with db.session_scope() as session:
        from sensorsense.services.assets import repository as repo

        assert repo.get_meta(session, f"cache:{metro['id']}:behaviour/14")


def test_persisted_results_removed_with_asset(client):
    a = create(client, "Cached Airport", "airport", seed=8)
    assert client.get(f"{API}/assets/{a['id']}/alerts").status_code == 200
    key = f"cache:{a['id']}:alerts"
    from sensorsense.services.assets import repository as repo

    with db.session_scope() as session:
        assert repo.get_meta(session, key)
    assert client.delete(f"{API}/assets/{a['id']}").status_code == 204
    with db.session_scope() as session:
        assert repo.get_meta(session, key) is None


def test_persisted_caches_keyed_by_analytics_fingerprint(client, metro, monkeypatch):
    """A result (and status) persisted under analytics code fingerprint A is not served once
    the code fingerprint is B: it is recomputed and overwritten with B."""
    from sensorsense.services.analytics import ml
    from sensorsense.services.assets import repository as repo
    from sensorsense.services.common import fingerprint

    aid = metro["id"]
    assert len(fingerprint.analytics_fingerprint()) == 16
    try:
        fingerprint.set_fingerprint("A" * 16)
        sensors.clear_cache()
        assets.save_cached_result(aid, "probe", assets.version(aid), {"v": "A"})
        assert assets.load_cached_result(aid, "probe", assets.version(aid)) == {"v": "A"}
        url = f"{API}/assets/{aid}/behaviour"
        assert client.get(url).status_code == 200            # persisted under A
        analytics.status_by_code(aid)
        assert assets.cached_status(aid)[1] is not None

        fingerprint.set_fingerprint("B" * 16)               # analytics code changed
        sensors.clear_cache()                               # as after a restart
        assert assets.load_cached_result(aid, "probe", assets.version(aid)) is None
        assert assets.cached_status(aid)[1] is None
        calls = []
        monkeypatch.setattr(ml, "entry", lambda *a: calls.append(a))   # -> 503 if called
        assert client.get(url).status_code == 503           # not served from the A row
        assert calls
        monkeypatch.undo()
        assert client.get(url).status_code == 200           # recomputed, overwritten
        with db.session_scope() as session:
            raw = repo.get_meta(session, f"cache:{aid}:behaviour/14")
        assert '"code": "BBBBBBBBBBBBBBBB"' in raw
        analytics.status_by_code(aid)
        assert assets.cached_status(aid)[1] is not None
    finally:
        fingerprint.set_fingerprint(None)
        sensors.clear_cache()
