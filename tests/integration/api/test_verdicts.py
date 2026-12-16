"""Round 4: analyst verdicts on alert acknowledgements (migration 0003, ack round trip,
behaviour cache keyed by a hash of the verdicts)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config

from sensorsense.contracts import schemas as s
from sensorsense.db.session import ROOT
from sensorsense.services.analytics import service as analytics
from sensorsense.services.assets import service as assets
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


@pytest.fixture()
def placeholders(monkeypatch):
    from sensorsense.services.analytics import ml

    monkeypatch.setattr(ml, "entry", fakes.fake_ml_entry)
    sensors.clear_cache()
    fakes.FAKE_ASSESS_CALLS.clear()
    yield
    sensors.clear_cache()


@pytest.fixture(scope="module")
def dam(client):
    return create(client, "Verdict Dam", "dam", seed=6)


def _episode(client, asset_id: str) -> s.AlertEpisode:
    res = client.get(f"{API}/assets/{asset_id}/alerts")
    assert res.status_code == 200, res.text
    tl = s.AlertTimeline(**res.json())
    assert tl.episodes, "the fake template's injected step must produce an alert episode"
    return tl.episodes[-1]


def _timeline_episode(client, asset_id: str, alert_id: str) -> dict:
    eps = {e["id"]: e for e in client.get(f"{API}/assets/{asset_id}/alerts").json()["episodes"]}
    return eps[alert_id]


# --------------------------------------------------------------------------- round trip
def test_verdict_round_trip(client, dam, placeholders):
    aid = dam["id"]
    ep = _episode(client, aid)
    assert ep.verdict is None
    url = f"{API}/assets/{aid}/alerts/{ep.id}/ack"

    res = client.post(url, json={"acknowledged_by": "eng", "verdict": "confirmed"})
    assert res.status_code == 200, res.text
    assert res.json()["verdict"] == "confirmed" and res.json()["acknowledged"]
    sensors.clear_cache()                                  # survives recomputation
    assert _timeline_episode(client, aid, ep.id)["verdict"] == "confirmed"

    res = client.post(url, json={"acknowledged_by": "eng", "verdict": "false_alarm"})
    assert res.status_code == 200 and res.json()["verdict"] == "false_alarm"   # changed
    assert _timeline_episode(client, aid, ep.id)["verdict"] == "false_alarm"

    res = client.post(url, json={"acknowledged_by": "ops", "note": "re-checked"})
    assert res.status_code == 200 and res.json()["verdict"] == "false_alarm"   # omitted: kept
    assert res.json()["acknowledged_by"] == "ops"

    res = client.post(url, json={"acknowledged_by": "ops", "verdict": "known_cause"})
    assert _timeline_episode(client, aid, ep.id)["verdict"] == "known_cause"

    res = client.post(url, json={"acknowledged_by": "ops", "verdict": None})
    assert res.status_code == 200 and res.json()["verdict"] is None           # explicit clear
    assert _timeline_episode(client, aid, ep.id)["verdict"] is None
    assert analytics.asset_verdicts(aid) == {}


@pytest.mark.parametrize("verdict", ["maybe", "CONFIRMED", 1, ""])
def test_invalid_verdict_is_422(client, dam, placeholders, verdict):
    ep = _episode(client, dam["id"])
    body = problem(client.post(f"{API}/assets/{dam['id']}/alerts/{ep.id}/ack",
                               json={"acknowledged_by": "eng", "verdict": verdict}), 422)
    assert "verdict" in (body.get("detail") or "") + str(body.get("errors", ""))


# --------------------------------------------------------------------------- behaviour cache
def test_changed_verdict_invalidates_cached_behaviour(client, dam, placeholders):
    aid = dam["id"]
    ep = _episode(client, aid)
    ack = f"{API}/assets/{aid}/alerts/{ep.id}/ack"
    beh = f"{API}/assets/{aid}/behaviour"
    client.post(ack, json={"acknowledged_by": "eng", "verdict": None})
    version = assets.version(aid)
    fakes.FAKE_ASSESS_CALLS.clear()

    r0 = client.get(beh)
    assert r0.status_code == 200, r0.text
    a0 = s.BehaviourAssessment(**r0.json())
    assert a0.track_record is not None and a0.track_record.basis == "none"
    assert a0.summary is not None and a0.departure is not None
    assert client.get(beh).status_code == 200
    assert fakes.FAKE_ASSESS_CALLS == [{}]                  # second request served from cache

    client.post(ack, json={"acknowledged_by": "eng", "verdict": "confirmed"})
    a1 = s.BehaviourAssessment(**client.get(beh).json())
    assert fakes.FAKE_ASSESS_CALLS[-1] == {ep.id: "confirmed"}   # recomputed with verdicts
    assert a1.track_record.basis == "analyst_verdicts" and a1.track_record.confirmed == 1
    client.get(beh)
    assert len(fakes.FAKE_ASSESS_CALLS) == 2                # cached under the new hash

    client.post(ack, json={"acknowledged_by": "eng", "verdict": "false_alarm"})
    a2 = s.BehaviourAssessment(**client.get(beh).json())
    assert fakes.FAKE_ASSESS_CALLS[-1] == {ep.id: "false_alarm"}
    assert a2.track_record.false_alarms == 1 and a2.track_record.confirmed == 0

    sensors.clear_cache()                                   # as after a restart: persisted
    client.get(beh)
    assert len(fakes.FAKE_ASSESS_CALLS) == 3
    assert assets.version(aid) == version                   # verdicts are not data writes
    client.post(ack, json={"acknowledged_by": "eng", "verdict": None})


def test_assess_without_verdicts_parameter_is_called_as_before(client, dam, placeholders,
                                                               monkeypatch):
    from sensorsense.services.analytics import ml

    aid = dam["id"]
    ep = _episode(client, aid)
    client.post(f"{API}/assets/{aid}/alerts/{ep.id}/ack",
                json={"acknowledged_by": "eng", "verdict": "confirmed"})
    seen = []

    def old_assess(ad, window_days: int = 14):
        seen.append(window_days)
        return fakes.fake_assess(ad, window_days)

    monkeypatch.setattr(ml, "entry", lambda m, n: old_assess if (m, n) == ("behaviour", "assess")
                        else fakes.fake_ml_entry(m, n))
    sensors.clear_cache()
    assert not ml.accepts(old_assess, "verdicts") and ml.accepts(fakes.fake_assess, "verdicts")
    res = client.get(f"{API}/assets/{aid}/behaviour", params={"window_days": 21})
    assert res.status_code == 200, res.text
    assert seen == [21]
    client.post(f"{API}/assets/{aid}/alerts/{ep.id}/ack",
                json={"acknowledged_by": "eng", "verdict": "false_alarm"})
    client.get(f"{API}/assets/{aid}/behaviour", params={"window_days": 21})
    assert seen == [21]                   # verdicts not used -> cache key unchanged, no recompute
    client.post(f"{API}/assets/{aid}/alerts/{ep.id}/ack",
                json={"acknowledged_by": "eng", "verdict": None})


def test_verdicts_hash_is_order_independent():
    a = analytics.verdicts_hash({"x": "confirmed", "y": "false_alarm"})
    b = analytics.verdicts_hash({"y": "false_alarm", "x": "confirmed"})
    assert a == b and a != analytics.verdicts_hash({"x": "confirmed", "y": "known_cause"})


# --------------------------------------------------------------------------- migration 0003
def _alembic(conn) -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", str(conn.engine.url).replace("%", "%%"))
    cfg.attributes["connection"] = conn
    return cfg


def migration_head() -> str:
    """The newest Alembic revision (tests assert a migrated database is at head)."""
    from alembic.script import ScriptDirectory

    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    return ScriptDirectory.from_config(cfg).get_current_head()


def _engine(path) -> sa.Engine:
    return sa.create_engine("sqlite:///" + str(path).replace("\\", "/"))


def test_migration_0003_on_fresh_database(tmp_path):
    eng = _engine(tmp_path / "fresh.db")
    try:
        def version() -> str:
            with eng.connect() as conn:
                return conn.execute(sa.text("select version_num from alembic_version")).scalar()

        with eng.begin() as conn:
            command.upgrade(_alembic(conn), "0003")       # 0003 itself, on a fresh database
        cols = {c["name"]: c for c in sa.inspect(eng).get_columns("alert_ack")}
        assert "verdict" in cols and cols["verdict"]["nullable"]
        assert version() == "0003"
        with eng.begin() as conn:
            command.upgrade(_alembic(conn), "head")       # later revisions apply on top
        cols = {c["name"]: c for c in sa.inspect(eng).get_columns("alert_ack")}
        assert "verdict" in cols and cols["verdict"]["nullable"]
        assert version() == migration_head()
    finally:
        eng.dispose()


def test_migration_0003_on_existing_0002_schema(tmp_path):
    eng = _engine(tmp_path / "old.db")
    try:
        with eng.begin() as conn:
            command.upgrade(_alembic(conn), "0002")
        assert "verdict" not in {c["name"] for c in sa.inspect(eng).get_columns("alert_ack")}
        now = datetime.now(UTC).isoformat()
        with eng.begin() as conn:
            conn.execute(sa.text(
                "insert into asset (id, name, type, lon, lat, height, datum_level, "
                "description, seed, data_version, created_at, updated_at) values "
                "('a1', 'A', 'dam', 0, 0, 0, 0, '', 1, 0, :t, :t)"), {"t": now})
            conn.execute(sa.text(
                "insert into alert_ack (asset_id, alert_id, acknowledged_by, acknowledged_at, "
                "note) values ('a1', 'al-1', 'eng', :t, 'old ack')"), {"t": now})
        with eng.begin() as conn:
            command.upgrade(_alembic(conn), "head")
        with eng.connect() as conn:
            row = conn.execute(sa.text(
                "select alert_id, note, verdict from alert_ack")).one()
        assert tuple(row) == ("al-1", "old ack", None)       # existing ack kept, verdict null
        with eng.begin() as conn:
            conn.execute(sa.text("update alert_ack set verdict = 'confirmed'"))
            command.downgrade(_alembic(conn), "0002")        # and it is reversible
        assert "verdict" not in {c["name"] for c in sa.inspect(eng).get_columns("alert_ack")}
    finally:
        eng.dispose()
