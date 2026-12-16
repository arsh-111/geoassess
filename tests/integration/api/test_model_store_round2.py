"""Model store round 2 (backend part): persisted counters, per-kind code fingerprints,
stored lag / forecast kinds (forecast refit after 7 new days) and the replay results cache."""

from __future__ import annotations

import shutil
import threading
from datetime import timedelta

import numpy as np
import pandas as pd
import pytest
import sqlalchemy as sa

from sensorsense.analytics import conformal
from sensorsense.analytics import lag as lag_mod
from sensorsense.contracts import schemas as s
from sensorsense.db import session_scope
from sensorsense.db.models import Asset, Meta, ModelArtifactRow
from sensorsense.modelstore import ModelStore, jobs, registry
from sensorsense.modelstore import hitcounts as counters_mod
from sensorsense.modelstore.hitcounts import Counters, counters
from sensorsense.services.analytics import ml, replay_cache
from sensorsense.services.analytics import service as analytics
from sensorsense.services.common import fingerprint
from sensorsense.services.sensors import service as sensors

from . import fakes
from .conftest import API, create
from .test_model_store import SCHEMA, gen, make_ad, model_dir, put, response_code, rows  # noqa: F401


# =========================================================================== counters
def test_counters_survive_a_restart(database, gen, model_dir):  # noqa: F811
    ad = make_ad(gen)
    aid = ad.asset_id
    counters.reset(aid)
    st = ModelStore(ad)
    assert st.get("baseline", response_code(ad), schema_version=SCHEMA) is None    # miss
    put(st)
    for _ in range(3):
        assert st.get("baseline", response_code(ad), schema_version=SCHEMA) is not None
    counters.flush()                     # what the gateway's shutdown / atexit does
    counters.forget_process_state()

    restarted = Counters()               # a new process on the same database
    c = restarted.get(aid)
    assert (c["hits"], c["misses"]) == (3, 1) and c["since"] is not None
    restarted.add(aid, "hits")
    restarted.add(aid, "misses", 2)
    c2 = restarted.get(aid)
    assert (c2["hits"], c2["misses"], c2["since"]) == (4, 3, c["since"])
    assert counters.get(aid)["hits"] == 4          # the other "process" sees the same row
    assert counters_mod.hit_ratio(aid) == round(4 / 7, 4)


def test_counter_increments_are_batched_and_atomic(database, monkeypatch):
    monkeypatch.setattr(counters_mod, "FLUSH_EVERY_N", 10**9)
    monkeypatch.setattr(counters_mod, "FLUSH_EVERY_S", 10**9)
    aid = "counter-atomic"
    a, b = Counters(), Counters()        # two processes
    a.reset(aid)
    for _ in range(50):
        a.add(aid, "hits")
    assert a.writes == 0                 # hot path: no database write per event
    barrier = threading.Barrier(4)

    def work(c: Counters):
        barrier.wait()
        for i in range(250):
            c.add(aid, "hits" if i % 2 else "misses")
            if i % 50 == 0:
                c.flush()
        c.flush()

    threads = [threading.Thread(target=work, args=(c,)) for c in (a, b, a, b)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    total = Counters().get(aid)
    assert total["hits"] == 50 + 4 * 125 and total["misses"] == 4 * 125


def test_counter_background_flush_does_not_block(database, monkeypatch):
    monkeypatch.setattr(counters_mod, "FLUSH_EVERY_N", 5)
    aid = "counter-bg"
    c = Counters()
    c.reset(aid)
    for _ in range(5):
        c.add(aid, "hits")               # the 5th starts a background flush
    for _ in range(200):
        if c.writes:
            break
        threading.Event().wait(0.02)
    assert c.writes >= 1
    assert Counters().get(aid)["hits"] == 5


def test_models_summary_reports_persisted_counters(client):
    a = create(client, "Counter Dam", "dam", seed=21)
    aid = a["id"]
    st = ModelStore(sensors.load_asset_data(aid))
    counters.reset(aid)
    assert st.get("baseline", response_code(st.ad), schema_version=SCHEMA) is None
    put(st)
    assert st.get("baseline", response_code(st.ad), schema_version=SCHEMA) is not None
    counters.flush()                     # shutdown, then a restart (no in-process state)
    counters.forget_process_state()
    summary = s.ModelStoreSummary(**client.get(f"{API}/assets/{aid}/models").json())
    assert summary.hits is not None and summary.misses is not None
    assert summary.hits >= 1 and summary.misses >= 1 and summary.counters_since is not None
    assert summary.last_hit_ratio == round(summary.hits / (summary.hits + summary.misses), 4)
    assert client.delete(f"{API}/assets/{aid}").status_code == 204
    assert counters.get(aid)["hits"] == 0          # a deleted asset's counters are dropped


# =========================================================================== per-kind code
def test_editing_one_kinds_module_invalidates_only_that_kind(database, gen, model_dir):  # noqa: F811
    ad = make_ad(gen)
    put(ModelStore(ad))                                        # baseline
    put(ModelStore(ad), "behaviour_reference", "asset")
    put(ModelStore(ad), "departure_reference", "asset")
    by = {r.kind: r for r in rows(ad.asset_id)}
    assert by["baseline"].code_fingerprint == fingerprint.kind_fingerprint("baseline", SCHEMA)
    fingerprint.set_kind_fingerprint("departure_reference", "explain-py-edited")
    try:
        st = ModelStore(ad)
        assert st.get("departure_reference", "asset", schema_version=SCHEMA) is None
        assert st.get("baseline", response_code(ad), schema_version=SCHEMA) is not None
        assert st.get("behaviour_reference", "asset", schema_version=SCHEMA) is not None
    finally:
        fingerprint.set_kind_fingerprint("departure_reference", None)
    by = {r.kind: r for r in rows(ad.asset_id)}
    assert (by["departure_reference"].status, by["departure_reference"].stale_reason) == \
        ("stale", "code_changed")
    assert by["baseline"].status == by["behaviour_reference"].status == "active"


def test_kind_fingerprint_hashes_only_the_listed_modules(tmp_path, monkeypatch):
    from sensorsense.analytics import store as ml_store

    src = fingerprint._ANALYTICS_DIR
    dst = tmp_path / "analytics"
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__"))
    monkeypatch.setattr(fingerprint, "_ANALYTICS_DIR", dst)
    monkeypatch.setattr(ml_store, "KIND_MODULES", {
        "baseline": ["accessor.py", "baseline"],
        "departure_reference": ["sensorsense.analytics.explain", "analytics/baseline.py"],
    }, raising=False)
    monkeypatch.setattr(fingerprint, "_override", None)
    fingerprint._kind_hash.cache_clear()

    def fps():
        fingerprint._kind_hash.cache_clear()
        return {k: fingerprint.kind_fingerprint(k, 1) for k in ("baseline", "departure_reference")}

    assert fingerprint.kind_modules("departure_reference") == ["baseline.py", "explain.py"]
    before = fps()
    assert before["baseline"] != before["departure_reference"]
    assert fingerprint.kind_fingerprint("baseline", 2) != before["baseline"]   # SCHEMA_VERSION
    (dst / "explain.py").write_text((dst / "explain.py").read_text("utf-8") + "\n# edit\n",
                                    "utf-8")
    after = fps()
    assert after["baseline"] == before["baseline"]                  # explain.py not listed
    assert after["departure_reference"] != before["departure_reference"]
    (dst / "baseline.py").write_text((dst / "baseline.py").read_text("utf-8") + "\n# e\n",
                                     "utf-8")
    again = fps()
    assert again["baseline"] != after["baseline"]
    assert again["departure_reference"] != after["departure_reference"]
    # a kind without a module list keeps the global analytics fingerprint
    assert fingerprint.kind_fingerprint("lag") == fingerprint.analytics_fingerprint()
    fingerprint._kind_hash.cache_clear()


# =========================================================================== lag + forecast
@pytest.fixture()
def stored_kinds(monkeypatch):
    """Store-aware doubles of analyze_lag / forecast using the analytics' protocol form."""
    fits = {"lag": 0, "forecast": 0}

    def train_window(ad, codes, **extra):
        return {"start": None, "end": ad.data_range()[1].isoformat(), "inputs": codes,
                "n_samples": 100, **extra}

    def fake_lag(ad, code, driver, store=None):
        subject = f"{code}|{driver}"
        inputs = [code, ad.driver_sensors[driver]]
        hit = store.get("lag", subject, {"schema_version": 1, "inputs": inputs}) \
            if store is not None else None
        if hit is None:
            fits["lag"] += 1
            est = float(ad.as_series(code, "D").head(20).mean())
            if store is not None:
                store.put("lag", subject, ({"schema_version": 1, "est": est},
                                           {"boot": np.arange(4.0)}),
                          train_window(ad, inputs), {"agreement": 1.0})
        return {"code": code, "sensor_id": code, "driver": driver, "resolution": "D",
                "lag_hours": 24.0, "accepted": True, "agreement": "1/1",
                "agreeing_methods": ["xcorr"], "methods": {}}

    def fake_forecast(ad, code, horizon_hours=72, store=None):
        hit = store.get("forecast", code, {"schema_version": 1, "inputs": [code]}) \
            if store is not None else None
        if hit is None:
            fits["forecast"] += 1
            if store is not None:
                store.put("forecast", code, ({"schema_version": 1},
                                             {"weights": np.ones(3)}),
                          train_window(ad, [code], refit_after_days=7), {"coverage": 0.9})
        end = ad.data_range()[1]
        latest = float(ad.as_series(code, "D").iloc[-1])
        return {"code": code, "sensor_id": code, "method": "fake", "coverage_target": 0.9,
                "origin": end.isoformat(), "latest": latest,
                "points": [{"timestamp": (end + pd.Timedelta(hours=6)).isoformat(),
                            "horizon_hours": 6, "yhat": latest, "lower": latest - 1,
                            "upper": latest + 1}]}

    monkeypatch.setattr(lag_mod, "analyze_lag", fake_lag)
    monkeypatch.setattr(conformal, "forecast", fake_forecast)
    monkeypatch.setattr(ml, "entry", fakes.fake_ml_entry)
    sensors.clear_cache()
    yield fits
    sensors.clear_cache()


def _append(aid: str, code: str, days: int) -> None:
    ad = sensors.load_asset_data(aid)
    end = ad.data_range()[1]
    last = float(ad.as_series(code, "D").iloc[-1])
    sensors.ingest_readings(aid, code, s.ReadingBatch(readings=[
        s.Reading(timestamp=(end + pd.Timedelta(days=d)).to_pydatetime(), value=last)
        for d in range(1, days + 1)]))


def _active(aid: str, kind: str) -> list[ModelArtifactRow]:
    return [r for r in rows(aid) if r.kind == kind and r.status == "active"]


def test_lag_and_forecast_are_stored_and_reused(client, stored_kinds):
    fits = stored_kinds
    aid = create(client, "Lag Forecast Dam", "dam", seed=22)["id"]
    ad = sensors.load_asset_data(aid)
    code, driver = response_code(ad), ad.drivers[0]
    r1 = client.get(f"{API}/assets/{aid}/sensors/{code}/lag", params={"driver": driver})
    assert r1.status_code == 200, r1.text
    assert client.get(f"{API}/assets/{aid}/sensors/{code}/forecast").status_code == 200
    assert fits == {"lag": 1, "forecast": 1}
    (lg,), (fc,) = _active(aid, "lag"), _active(aid, "forecast")
    assert lg.subject == f"{code}|{driver}" and fc.subject == code
    assert fc.refit_due_at - fc.trained_at == timedelta(days=7)        # ML cadence
    assert fc.code_fingerprint == fingerprint.kind_fingerprint("forecast", "1")

    sensors.clear_cache()                                               # restart
    r2 = client.get(f"{API}/assets/{aid}/sensors/{code}/lag", params={"driver": driver})
    assert r2.json() == r1.json()
    assert client.get(f"{API}/assets/{aid}/sensors/{code}/forecast").status_code == 200
    assert fits == {"lag": 1, "forecast": 1}                            # loaded, not fitted


def test_forecast_refits_after_seven_new_days(client, stored_kinds):
    fits = stored_kinds
    aid = create(client, "Forecast Cadence Dam", "dam", seed=23)["id"]
    code = response_code(sensors.load_asset_data(aid))
    analytics.forecast_of(aid, code)
    assert fits["forecast"] == 1
    _append(aid, code, 3)                       # 3 new days: applied on the latest data
    f = analytics.forecast_of(aid, code)
    assert fits["forecast"] == 1
    assert f.origin.date() == sensors.load_asset_data(aid).data_range()[1].date()
    assert registry.due_kinds(aid, sensors.load_asset_data(aid).data_range()[1]) == []
    _append(aid, code, 5)                       # 8 new days: due -> refit before applying
    analytics.forecast_of(aid, code)
    assert fits["forecast"] == 2
    hist = sorted((r for r in rows(aid) if r.kind == "forecast"), key=lambda r: r.version)
    assert [(r.version, r.status) for r in hist] == [(1, "superseded"), (2, "active")]
    assert hist[0].stale_reason == "refit_due" and hist[1].reason == "scheduled_refit"


def test_scheduler_and_retrain_refit_lag_and_forecast(client, stored_kinds):
    fits = stored_kinds
    aid = create(client, "Lag Forecast Retrain Dam", "dam", seed=24)["id"]
    ad = sensors.load_asset_data(aid)
    code, driver = response_code(ad), ad.drivers[0]
    analytics.lag_of(aid, code, driver)
    analytics.forecast_of(aid, code)
    assert fits == {"lag": 1, "forecast": 1}

    # scheduler: 8 days of new data make the forecast due (data cadence from the ML metadata)
    _append(aid, ad.list_codes(include_drivers=False)[1], 8)
    data_end = sensors.load_asset_data(aid).data_range()[1]
    assert registry.due_kinds(aid, data_end) == ["forecast"]
    from sensorsense.services.gateway.scheduler import Evaluator

    summary = Evaluator(interval=3600, initial_delay=0).run_once()
    assert summary.get("refitted", {}).get(aid) == ["forecast"]
    assert fits == {"lag": 1, "forecast": 2}
    assert [(r.version, r.reason) for r in _active(aid, "forecast")] == [(2, "scheduled_refit")]

    # manual retrain of exactly these kinds
    res = client.post(f"{API}/assets/{aid}/models/retrain", json={"kinds": ["forecast", "lag"]})
    assert res.status_code == 202, res.text
    assert s.RetrainResult(**res.json()).queued_kinds == ["lag", "forecast"]
    job = jobs.wait(aid, 120)
    assert job is not None and job.error is None, job.error
    assert fits == {"lag": 2, "forecast": 3}
    assert [(r.version, r.reason) for r in _active(aid, "lag")] == [(2, "manual")]
    assert [r.version for r in _active(aid, "forecast")] == [3]
    assert not [r for r in rows(aid) if r.status == "stale"]


# =========================================================================== replay cache
@pytest.fixture()
def replaying(monkeypatch):
    """behaviour.assess / alerts.alert_history doubles that take ``results_cache`` and
    replay a per-sensor daily status through it (as the ML entry points do)."""
    calls = {"replays": 0, "caches": []}

    def daily_status(ad, code, results_cache):
        key = f"alerts.daily_status/{code}"
        got = results_cache.get(key) if results_cache is not None else None
        if got is not None:
            return got
        calls["replays"] += 1
        z = ad.as_series(code, "D").diff().fillna(0.0)
        value = {"days": [t.isoformat() for t in z.index], "z": z.round(6).tolist()}
        if results_cache is not None:
            results_cache.put(key, value)
        return value

    def assess(ad, window_days=14, verdicts=None, store=None, results_cache=None):
        calls["caches"].append(results_cache)
        for c in ad.list_codes(include_drivers=False):
            daily_status(ad, c, results_cache)
        return fakes.fake_assess(ad, window_days, verdicts)

    def alert_history(ad, since=None, until=None, results_cache=None):
        calls["caches"].append(results_cache)
        for c in ad.list_codes(include_drivers=False):
            daily_status(ad, c, results_cache)
        return fakes.fake_alert_history(ad, since, until)

    table = {**fakes.FAKE_ML, ("behaviour", "assess"): assess,
             ("alerts", "alert_history"): alert_history}
    monkeypatch.setattr(ml, "entry", lambda m, n: table.get((m, n)))
    sensors.clear_cache()
    yield calls
    sensors.clear_cache()


def _drop_results(aid: str, keep_replays: bool = True) -> None:
    sensors.clear_cache()
    with session_scope() as session:
        session.execute(sa.update(Asset).where(Asset.id == aid).values(
            status_cache=None, status_version=None))
        q = sa.delete(Meta).where(Meta.key.like(f"cache:{aid}:%"))
        if keep_replays:
            q = q.where(~Meta.key.like(f"cache:{aid}:{replay_cache.PREFIX}%"))
        session.execute(q)


def test_results_cache_is_used_and_persisted(client, replaying):
    calls = replaying
    aid = create(client, "Replay Dam", "dam", seed=25)["id"]
    n = len(sensors.load_asset_data(aid).list_codes(include_drivers=False))
    assert client.get(f"{API}/assets/{aid}/behaviour").status_code == 200
    assert client.get(f"{API}/assets/{aid}/alerts").status_code == 200
    assert calls["replays"] == n                        # alerts reused behaviour's replays
    caches = {id(c) for c in calls["caches"]}
    assert len(caches) == 1 and isinstance(calls["caches"][0], replay_cache.ReplayCache)
    with session_scope() as session:
        keys = list(session.scalars(sa.select(Meta.key).where(
            Meta.key.like(f"cache:{aid}:{replay_cache.PREFIX}%"))))
    assert len(keys) == n

    _drop_results(aid)                                  # restart, results recomputed
    assert client.get(f"{API}/assets/{aid}/behaviour").status_code == 200
    assert calls["replays"] == n                        # replays from the persisted cache
    assert calls["caches"][-1].persisted_hits == n

    analytics_store = ModelStore(sensors.load_asset_data(aid))
    put(analytics_store, "departure_reference", "asset")   # new active model -> new token
    _drop_results(aid)
    assert client.get(f"{API}/assets/{aid}/alerts").status_code == 200
    assert calls["replays"] == 2 * n                    # keyed by the active model ids too

    _append(aid, response_code(sensors.load_asset_data(aid)), 1)    # new data version
    assert client.get(f"{API}/assets/{aid}/behaviour").status_code == 200
    assert calls["replays"] == 3 * n


def test_results_cache_only_passed_when_accepted(client, monkeypatch):
    seen = []

    def assess(ad, window_days=14, verdicts=None):
        seen.append(ad)
        return fakes.fake_assess(ad, window_days, verdicts)

    monkeypatch.setattr(ml, "entry",
                        lambda m, n: {**fakes.FAKE_ML, ("behaviour", "assess"): assess}
                        .get((m, n)))
    sensors.clear_cache()
    aid = create(client, "No Replay Dam", "dam", seed=26)["id"]
    assert client.get(f"{API}/assets/{aid}/behaviour").status_code == 200
    assert seen and ("replay_cache",) not in seen[0]._memo
    sensors.clear_cache()


def test_replay_codec_round_trips_exactly():
    import json

    ix = pd.date_range("2024-01-01", periods=6, freq="D", name="day")
    df = pd.DataFrame({"z": [0.1, np.nan, np.inf, 1 / 3, -0.0, 1e-300],
                       "level": [0, 1, 2, 3, 2, 1], "alert": [True, False] * 3,
                       "why": ["a", None, "b", "c", "d", "e"]}, index=ix)
    values = [df, df["z"], np.arange(6.0).reshape(2, 3), {"k": (1, 2.5), 3: ["x"]},
              pd.Timestamp("2024-01-01", tz="UTC"), [np.float64(0.1), np.int64(7)],
              df.tz_localize("UTC")]
    for v in values:
        r = replay_cache.decode(json.loads(json.dumps(replay_cache.encode(v), default=str)))
        if isinstance(v, pd.DataFrame):
            pd.testing.assert_frame_equal(r, v)
        elif isinstance(v, pd.Series):
            pd.testing.assert_series_equal(r, v)
        elif isinstance(v, np.ndarray):
            assert r.dtype == v.dtype and np.array_equal(r, v)
        else:
            assert r == v
    with pytest.raises(replay_cache.Unencodable):
        replay_cache.encode(object())


# =========================================================================== migration 0006
def test_migration_0006_upgrade_and_downgrade(tmp_path):
    from alembic import command

    from .test_verdicts import _alembic, _engine

    eng = _engine(tmp_path / "v5.db")
    try:
        with eng.begin() as conn:
            command.upgrade(_alembic(conn), "0005")
        assert "model_store_counter" not in sa.inspect(eng).get_table_names()
        with eng.begin() as conn:
            command.upgrade(_alembic(conn), "0006")
        cols = {c["name"] for c in sa.inspect(eng).get_columns("model_store_counter")}
        assert cols == {"asset_id", "hits", "misses", "refits", "since", "updated_at"}
        with eng.begin() as conn:
            conn.execute(sa.text("insert into model_store_counter (asset_id, since, updated_at) "
                                 "values ('a', '2026-01-01', '2026-01-01')"))
            conn.execute(sa.text("update model_store_counter set hits = hits + 2"))
            assert conn.execute(sa.text("select hits, misses from model_store_counter")) \
                .one() == (2, 0)
        with eng.begin() as conn:
            command.downgrade(_alembic(conn), "0005")
        assert "model_store_counter" not in sa.inspect(eng).get_table_names()
    finally:
        eng.dispose()
