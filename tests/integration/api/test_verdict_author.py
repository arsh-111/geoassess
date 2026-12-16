"""Verdict authorship (migration 0004): ``verdict_by`` / ``verdict_at`` on alert episodes.

A verdict on an episode someone else already acknowledged is stored under the verdict
author's name; the original acknowledgement (name, time, note) is kept and the author's note
is appended to it.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
import sqlalchemy as sa
from alembic import command

from sensorsense.contracts import schemas as s
from sensorsense.db import session_scope
from sensorsense.db.models import AlertAckRow
from sensorsense.services.analytics import service as analytics
from sensorsense.services.sensors import service as sensors

from . import fakes
from .conftest import API, create
from .test_verdicts import _alembic, _engine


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
    return create(client, "Verdict Author Dam", "dam", seed=8)


@pytest.fixture()
def episode(client, dam, placeholders):
    """An alert episode of the dam with no stored acknowledgement."""
    aid = dam["id"]
    res = client.get(f"{API}/assets/{aid}/alerts")
    assert res.status_code == 200, res.text
    eps = s.AlertTimeline(**res.json()).episodes
    assert eps, "the fake template's injected step must produce an alert episode"
    ep = eps[-1]

    def clear():
        with session_scope() as session:
            session.execute(sa.delete(AlertAckRow).where(AlertAckRow.asset_id == aid))

    clear()
    yield aid, ep.id, f"{API}/assets/{aid}/alerts/{ep.id}/ack"
    clear()


def _ep(client, aid: str, alert_id: str) -> s.AlertEpisode:
    eps = client.get(f"{API}/assets/{aid}/alerts").json()["episodes"]
    return s.AlertEpisode(**next(e for e in eps if e["id"] == alert_id))


def _post(client, url: str, body: dict) -> s.AlertEpisode:
    res = client.post(url, json=body)
    assert res.status_code == 200, res.text
    return s.AlertEpisode(**res.json())


# --------------------------------------------------------------------------- case 1
def test_verdict_on_unacknowledged_episode_sets_ack_and_verdict(client, episode):
    aid, alert_id, url = episode
    t0 = datetime.now(UTC)
    ep = _post(client, url, {"acknowledged_by": "alice", "note": "looked at it",
                             "verdict": "confirmed"})
    assert ep.acknowledged and ep.acknowledged_by == "alice"
    assert ep.acknowledgement_note == "looked at it"
    assert ep.verdict == "confirmed" and ep.verdict_by == "alice"
    assert ep.verdict_at is not None and ep.verdict_at >= t0.replace(microsecond=0)
    assert ep.acknowledged_at is not None
    sensors.clear_cache()
    again = _ep(client, aid, alert_id)                       # persisted, merged into timeline
    assert (again.verdict, again.verdict_by) == ("confirmed", "alice")
    assert again.verdict_at == ep.verdict_at


def test_explicit_null_verdict_on_unacknowledged_episode_records_author(client, episode):
    _, _, url = episode
    ep = _post(client, url, {"acknowledged_by": "alice", "verdict": None})
    assert ep.acknowledged_by == "alice" and ep.verdict is None
    assert ep.verdict_by == "alice" and ep.verdict_at is not None


# --------------------------------------------------------------------------- case 2
def test_verdict_on_acknowledged_episode_keeps_acknowledgement(client, episode):
    aid, alert_id, url = episode
    first = _post(client, url, {"acknowledged_by": "alice", "note": "pump trip"})
    assert first.verdict is None and first.verdict_by is None and first.verdict_at is None

    ep = _post(client, url, {"acknowledged_by": "bob", "note": "matches the outage log",
                             "verdict": "known_cause"})
    assert ep.acknowledged_by == "alice"                     # not overwritten
    assert ep.acknowledged_at == first.acknowledged_at
    assert ep.acknowledgement_note == "pump trip\nbob: matches the outage log"
    assert ep.verdict == "known_cause" and ep.verdict_by == "bob"
    assert ep.verdict_at is not None and ep.verdict_at >= first.acknowledged_at

    # an empty note leaves the stored note alone; the verdict author still changes
    ep2 = _post(client, url, {"acknowledged_by": "carol", "note": "  ", "verdict": "false_alarm"})
    assert ep2.acknowledged_by == "alice"
    assert ep2.acknowledgement_note == "pump trip\nbob: matches the outage log"
    assert (ep2.verdict, ep2.verdict_by) == ("false_alarm", "carol")
    assert ep2.verdict_at >= ep.verdict_at

    # an explicit null clears the verdict and records who cleared it
    ep3 = _post(client, url, {"acknowledged_by": "dave", "verdict": None})
    assert ep3.verdict is None and ep3.verdict_by == "dave"
    assert ep3.acknowledged_by == "alice"
    assert analytics.asset_verdicts(aid) == {}

    sensors.clear_cache()
    persisted = _ep(client, aid, alert_id)
    assert (persisted.acknowledged_by, persisted.verdict_by) == ("alice", "dave")
    assert persisted.acknowledgement_note == "pump trip\nbob: matches the outage log"


def test_verdict_note_on_acknowledgement_without_note(client, episode):
    _, _, url = episode
    _post(client, url, {"acknowledged_by": "alice"})
    ep = _post(client, url, {"acknowledged_by": "bob", "note": "confirmed on site",
                             "verdict": "confirmed"})
    assert ep.acknowledged_by == "alice"
    assert ep.acknowledgement_note == "bob: confirmed on site"


# --------------------------------------------------------------------------- case 3
def test_ack_without_verdict_behaves_as_before(client, episode):
    _, _, url = episode
    _post(client, url, {"acknowledged_by": "alice", "verdict": "confirmed"})
    ep = _post(client, url, {"acknowledged_by": "bob", "note": "re-checked"})
    assert ep.acknowledged_by == "bob"                       # re-acknowledgement overwrites
    assert ep.acknowledgement_note == "re-checked"
    assert (ep.verdict, ep.verdict_by) == ("confirmed", "alice")   # verdict and author kept

    fresh = _post(client, url, {"acknowledged_by": "bob"})
    assert fresh.acknowledgement_note is None and fresh.verdict_by == "alice"


def test_plain_ack_on_new_episode_has_no_verdict_author(client, episode):
    _, _, url = episode
    ep = _post(client, url, {"acknowledged_by": "alice", "note": "seen"})
    assert ep.acknowledged and ep.verdict is None
    assert ep.verdict_by is None and ep.verdict_at is None


# --------------------------------------------------------------------------- cache
def test_verdict_from_second_person_still_invalidates_behaviour_cache(client, episode):
    aid, alert_id, url = episode
    beh = f"{API}/assets/{aid}/behaviour"
    _post(client, url, {"acknowledged_by": "alice"})
    assert client.get(beh).status_code == 200
    n = len(fakes.FAKE_ASSESS_CALLS)
    _post(client, url, {"acknowledged_by": "bob", "verdict": "confirmed"})
    assert client.get(beh).status_code == 200
    assert len(fakes.FAKE_ASSESS_CALLS) == n + 1
    assert fakes.FAKE_ASSESS_CALLS[-1] == {alert_id: "confirmed"}
    # the same verdict from another person does not change the hash: served from cache
    _post(client, url, {"acknowledged_by": "carol", "verdict": "confirmed"})
    client.get(beh)
    assert len(fakes.FAKE_ASSESS_CALLS) == n + 1


# --------------------------------------------------------------------------- migration 0004
def _cols(eng) -> dict:
    return {c["name"]: c for c in sa.inspect(eng).get_columns("alert_ack")}


def test_migration_0004_upgrade_and_downgrade_on_existing_0003_database(tmp_path):
    eng = _engine(tmp_path / "v3.db")
    try:
        with eng.begin() as conn:
            command.upgrade(_alembic(conn), "0003")
        assert "verdict" in _cols(eng) and "verdict_by" not in _cols(eng)
        now = datetime.now(UTC).isoformat()
        with eng.begin() as conn:
            conn.execute(sa.text(
                "insert into asset (id, name, type, lon, lat, height, datum_level, "
                "description, seed, data_version, created_at, updated_at) values "
                "('a1', 'A', 'dam', 0, 0, 0, 0, '', 1, 0, :t, :t)"), {"t": now})
            conn.execute(sa.text(
                "insert into alert_ack (asset_id, alert_id, acknowledged_by, acknowledged_at, "
                "note, verdict) values ('a1', 'al-1', 'eng', :t, 'old ack', 'confirmed')"),
                {"t": now})

        with eng.begin() as conn:
            command.upgrade(_alembic(conn), "0004")
        cols = _cols(eng)
        assert cols["verdict_by"]["nullable"] and cols["verdict_at"]["nullable"]
        with eng.connect() as conn:
            assert conn.execute(sa.text("select version_num from alembic_version")).scalar() \
                == "0004"
            row = conn.execute(sa.text(
                "select alert_id, acknowledged_by, note, verdict, verdict_by, verdict_at "
                "from alert_ack")).one()
        assert tuple(row) == ("al-1", "eng", "old ack", "confirmed", None, None)

        with eng.begin() as conn:
            conn.execute(sa.text("update alert_ack set verdict_by = 'bob', verdict_at = :t"),
                         {"t": now})
            command.downgrade(_alembic(conn), "0003")
        cols = _cols(eng)
        assert "verdict_by" not in cols and "verdict_at" not in cols and "verdict" in cols
        with eng.connect() as conn:
            assert conn.execute(sa.text("select version_num from alembic_version")).scalar() \
                == "0003"
            row = conn.execute(sa.text(
                "select alert_id, acknowledged_by, note, verdict from alert_ack")).one()
        assert tuple(row) == ("al-1", "eng", "old ack", "confirmed")   # row survives

        with eng.begin() as conn:                                     # re-upgrade works
            command.upgrade(_alembic(conn), "head")
        assert "verdict_by" in _cols(eng)
    finally:
        eng.dispose()
