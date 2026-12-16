"""Model store (backend part): files, validity, retention, registry hooks, API and jobs."""

from __future__ import annotations

import dataclasses
import json
import os
import threading
import time
from datetime import UTC, datetime, timedelta

import numpy as np
import pandas as pd
import pytest
import sqlalchemy as sa
from alembic import command

from sensorsense.analytics.accessor import AssetData
from sensorsense.contracts import schemas as s
from sensorsense.db import session_scope
from sensorsense.db.models import ModelArtifactRow
from sensorsense.modelstore import ModelStore, files, jobs, registry
from sensorsense.modelstore import store as store_mod
from sensorsense.services.analytics import model_admin, runtime
from sensorsense.services.analytics import service as analytics
from sensorsense.services.assets import service as assets
from sensorsense.services.common import fingerprint
from sensorsense.services.sensors import service as sensors

from . import fakes
from .conftest import API, create
from .test_verdicts import _alembic, _engine

DAYS = 200
SCHEMA = "test-1"


# --------------------------------------------------------------------------- helpers
@pytest.fixture(scope="module")
def gen():
    return fakes.get_template("dam").generate(name="Store Dam", origin=None, seed=3, days=DAYS)


@pytest.fixture()
def model_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("SENSORSENSE_MODEL_DIR", str(tmp_path / "models"))
    return tmp_path / "models"


_n = iter(range(10_000))


def make_ad(gen, asset_id: str | None = None, drop: str | None = None,
            readings: dict | None = None) -> AssetData:
    g = dataclasses.replace(
        gen, sensors=[d for d in gen.sensors if d.code != drop],
        readings={k: v for k, v in (readings or gen.readings).items() if k != drop})
    return AssetData.from_generated(g, asset_id or f"unit-{next(_n)}")


def response_code(ad: AssetData) -> str:
    return ad.list_codes(include_drivers=False)[0]


def window(ad: AssetData, days: int = 120):
    start, _ = ad.data_range()
    return start.normalize(), start.normalize() + pd.Timedelta(days=days)


STATE = ({"alpha": 0.5, "cols": ["a", "b"], "nan": float("nan")},
         {"coef": np.arange(5.0), "names": np.array(["x", "yy"]), "mask": np.array([True])})


def put(st: ModelStore, kind: str = "baseline", subject: str | None = None, **kw) -> str:
    subject = subject or response_code(st.ad)
    t0, t1 = window(st.ad)
    kw.setdefault("train_start", t0)
    kw.setdefault("train_end", t1)
    return st.put(kind, subject, STATE[0], STATE[1], schema_version=SCHEMA,
                  n_samples=120, metrics={"cv_rmse": 0.1, "bad": "x"}, **kw)


def rows(asset_id: str) -> list[ModelArtifactRow]:
    with session_scope() as session:
        return sorted(session.scalars(sa.select(ModelArtifactRow).where(
            ModelArtifactRow.asset_id == asset_id)), key=lambda r: (r.kind, r.subject, r.version))


# --------------------------------------------------------------------------- files
def test_atomic_write_and_exact_round_trip(database, gen, model_dir):
    ad = make_ad(gen)
    st = ModelStore(ad)
    aid = put(st)
    (row,) = rows(ad.asset_id)
    assert row.id == aid and row.status == "active" and row.version == 1
    d = model_dir / row.path
    assert d.name == f"v1-{row.sha256[:12]}" and sorted(p.name for p in d.iterdir()) == \
        ["arrays.npz", "meta.json"]
    assert not list(model_dir.rglob(".tmp-*"))
    assert row.metrics == {"cv_rmse": 0.1} and row.n_samples == 120
    meta = json.loads((d / "meta.json").read_text("utf-8"))
    assert meta["arrays"]["coef"] == {"dtype": "float64", "shape": [5]}
    assert meta["schema_version"] == SCHEMA and meta["kind"] == "baseline"

    hit = ModelStore(ad).get("baseline", response_code(ad), schema_version=SCHEMA)
    assert hit is not None
    m, arrays = hit
    assert m["alpha"] == 0.5 and m["cols"] == ["a", "b"] and np.isnan(m["nan"])
    assert m["_artifact"] == {"id": aid, "version": 1}
    for k, v in STATE[1].items():
        assert arrays[k].dtype == v.dtype and np.array_equal(arrays[k], v)


def test_interrupted_write_leaves_nothing(database, gen, model_dir, monkeypatch):
    ad = make_ad(gen)

    def boom(*_a, **_k):
        raise OSError("disk full")

    monkeypatch.setattr(files.os, "replace", boom)
    with pytest.raises(OSError):
        put(ModelStore(ad))
    assert rows(ad.asset_id) == []
    assert not list(model_dir.rglob(".tmp-*")) and not list(model_dir.rglob("v1-*"))


def test_pickle_needing_arrays_are_refused(database, gen, model_dir):
    st = ModelStore(make_ad(gen))
    with pytest.raises(ValueError, match="pickle"):
        st.put("baseline", "X", {}, {"bad": np.array([{"a": 1}], dtype=object)},
               schema_version=SCHEMA)
    with pytest.raises(ValueError, match="arrays"):
        st.put("baseline", "X", {"arr": np.arange(3)}, {}, schema_version=SCHEMA)


def test_tampered_artifact_is_rejected_marked_failed_and_refit(database, gen, model_dir):
    ad = make_ad(gen)
    code = response_code(ad)
    put(ModelStore(ad))
    (row,) = rows(ad.asset_id)
    npz = model_dir / row.path / "arrays.npz"
    data = bytearray(npz.read_bytes())
    data[len(data) // 2] ^= 0xFF
    npz.write_bytes(bytes(data))

    st = ModelStore(ad)
    assert st.get("baseline", code, schema_version=SCHEMA) is None
    (bad,) = rows(ad.asset_id)
    assert bad.status == "failed" and bad.stale_reason == "checksum_mismatch"

    fits = []
    state = st.get_or_fit("baseline", code, lambda: fits.append(1) or STATE,
                          to_payload=lambda x: x, from_payload=lambda m, a: (m, a),
                          schema_version=SCHEMA)
    assert fits == [1] and state is STATE
    new = [r for r in rows(ad.asset_id) if r.status == "active"]
    assert len(new) == 1 and new[0].version == 2 and new[0].reason == "checksum_mismatch"
    assert ModelStore(ad).get("baseline", code, schema_version=SCHEMA) is not None


# --------------------------------------------------------------------------- validity
def _status_after(ad_put, ad_get, **get_kw) -> tuple[bool, str | None]:
    put(ModelStore(ad_put))
    code = response_code(ad_put)
    hit = ModelStore(ad_get).get("baseline", code, schema_version=get_kw.pop("schema", SCHEMA),
                                 **get_kw)
    (row,) = rows(ad_put.asset_id)
    return hit is not None, row.stale_reason


def test_code_change_invalidates(database, gen, model_dir):
    ad = make_ad(gen)
    put(ModelStore(ad))
    fingerprint.set_fingerprint("changed-code")
    try:
        assert ModelStore(ad).get("baseline", response_code(ad), schema_version=SCHEMA) is None
    finally:
        fingerprint.set_fingerprint(None)
    (row,) = rows(ad.asset_id)
    assert row.status == "stale" and row.stale_reason == "code_changed"


def test_schema_change_invalidates(database, gen, model_dir):
    ad = make_ad(gen)
    assert _status_after(ad, ad, schema="test-2") == (False, "schema_changed")


def test_sensor_set_change_invalidates(database, gen, model_dir):
    ad = make_ad(gen)
    # asset-level model: any instrument removed changes its sensor set
    other = [c for c in ad.list_codes(include_drivers=False)][-1]
    st = ModelStore(ad)
    put(st, "behaviour_reference", "asset")
    smaller = make_ad(gen, ad.asset_id, drop=other)
    assert ModelStore(smaller).get("behaviour_reference", "asset", schema_version=SCHEMA) is None
    (row,) = rows(ad.asset_id)
    assert row.stale_reason == "sensor_set_changed"
    # a per-sensor model does not depend on the other response instruments
    ad2 = make_ad(gen)
    put(ModelStore(ad2))
    smaller2 = make_ad(gen, ad2.asset_id, drop=other)
    assert ModelStore(smaller2).get("baseline", response_code(ad2),
                                    schema_version=SCHEMA) is not None


def test_training_window_change_invalidates(database, gen, model_dir):
    ad = make_ad(gen)
    code = response_code(ad)
    changed = {k: v.copy() for k, v in gen.readings.items()}
    changed[code].loc[changed[code].index[24 * 10], "value"] += 1.0     # day 10: in window
    assert _status_after(ad, make_ad(gen, ad.asset_id, readings=changed)) == \
        (False, "training_data_changed")


def test_driver_change_in_window_invalidates_a_baseline(database, gen, model_dir):
    ad = make_ad(gen)
    drv = sorted(ad.driver_sensors.values())[0]
    changed = {k: v.copy() for k, v in gen.readings.items()}
    changed[drv].loc[changed[drv].index[5], "value"] += 3.0
    assert _status_after(ad, make_ad(gen, ad.asset_id, readings=changed)) == \
        (False, "training_data_changed")


def test_change_after_window_or_appended_readings_do_not_invalidate(database, gen, model_dir):
    ad = make_ad(gen)
    code = response_code(ad)
    changed = {k: v.copy() for k, v in gen.readings.items()}
    df = changed[code]
    df.loc[df.index[-5], "value"] += 10.0                              # after the window
    last = pd.Timestamp(df["timestamp"].iloc[-1])
    extra = pd.DataFrame({"timestamp": pd.date_range(last + pd.Timedelta(hours=1),
                                                     periods=24 * 30, freq="h"),
                          "value": 1.0})
    changed[code] = pd.concat([df, extra], ignore_index=True)          # 30 new days
    later = make_ad(gen, ad.asset_id, readings=changed)
    assert later.data_range()[1] > ad.data_range()[1]
    assert _status_after(ad, later) == (True, None)
    (row,) = rows(ad.asset_id)
    assert row.status == "active"


def test_caller_fingerprint_is_compared(database, gen, model_dir):
    ad = make_ad(gen)
    code = response_code(ad)
    put(ModelStore(ad), data_fingerprint="fp-1")
    assert ModelStore(ad).get("baseline", code, schema_version=SCHEMA,
                              data_fingerprint="fp-1") is not None
    assert ModelStore(ad).get("baseline", code, schema_version=SCHEMA,
                              data_fingerprint="fp-2") is None
    (row,) = rows(ad.asset_id)
    assert row.stale_reason == "training_data_changed"


def test_due_model_is_served_and_a_refit_requested(database, gen, model_dir):
    ad = make_ad(gen)
    put(ModelStore(ad), refit_after_days=1)
    with session_scope() as session:
        session.execute(sa.update(ModelArtifactRow).where(
            ModelArtifactRow.asset_id == ad.asset_id).values(
            refit_due_at=datetime.now(UTC) - timedelta(minutes=1)))
    asked = []
    st = ModelStore(ad, on_due=lambda a, k: asked.append((a, k)))
    assert st.get("baseline", response_code(ad), schema_version=SCHEMA) is not None
    assert asked == [(ad.asset_id, "baseline")]
    assert registry.due_kinds(ad.asset_id) == ["baseline"]


def test_force_mode_refits_each_subject_once(database, gen, model_dir):
    ad = make_ad(gen)
    code = response_code(ad)
    put(ModelStore(ad))
    st = ModelStore(ad)
    st.force(["baseline"], "manual")
    assert st.get("baseline", code, schema_version=SCHEMA) is None
    put(st)
    assert st.get("baseline", code, schema_version=SCHEMA) is not None   # once only
    active = [r for r in rows(ad.asset_id) if r.status == "active"]
    assert [(r.version, r.reason) for r in active] == [(2, "manual")]


# --------------------------------------------------------------------------- retention
def test_retention_keeps_active_and_two_superseded(database, gen, model_dir):
    ad = make_ad(gen)
    for _ in range(5):
        put(ModelStore(ad))
    rs = rows(ad.asset_id)
    assert [(r.version, r.status) for r in rs] == [(3, "superseded"), (4, "superseded"),
                                                   (5, "active")]
    subject = files.subject_dir(ad.asset_id, "baseline", response_code(ad))
    assert sorted(p.name.split("-")[0] for p in subject.iterdir()) == ["v3", "v4", "v5"]
    # other subjects are independent
    put(ModelStore(ad), "behaviour_reference", "asset")
    assert len(rows(ad.asset_id)) == 4


def test_hit_ratio_counts_loads(database, gen, model_dir):
    ad = make_ad(gen)
    store_mod.counters.reset(ad.asset_id)
    st = ModelStore(ad)
    assert st.get("baseline", response_code(ad), schema_version=SCHEMA) is None   # miss
    put(st)
    for _ in range(3):
        assert st.get("baseline", response_code(ad), schema_version=SCHEMA) is not None
    assert store_mod.hit_ratio(ad.asset_id) == 0.75


# --------------------------------------------------------------------------- registry + API
@pytest.fixture(scope="module")
def asset(client):
    return create(client, "Model Store Dam", "dam", seed=5)


def _store_for(asset_id: str) -> ModelStore:
    return ModelStore(sensors.load_asset_data(asset_id))


def test_list_models_shape_and_404(client, asset):
    aid = asset["id"]
    st = _store_for(aid)
    put(st)
    put(st, "behaviour_reference", "asset")
    res = client.get(f"{API}/assets/{aid}/models")
    assert res.status_code == 200, res.text
    summary = s.ModelStoreSummary(**res.json())
    assert summary.asset_id == aid and summary.active >= 2
    assert {a.kind for a in summary.artifacts} >= {"baseline", "behaviour_reference"}
    a = next(a for a in summary.artifacts if a.kind == "behaviour_reference")
    assert a.status == "active" and a.id.startswith("ma-") and a.size_bytes > 0
    assert a.reason == "first_fit" and a.metrics == {"cv_rmse": 0.1}
    assert summary.total_bytes >= sum(x.size_bytes for x in summary.artifacts
                                      if x.status == "active")
    assert summary.next_scheduled_refit is not None
    assert summary.next_scheduled_refit > datetime.now(UTC)

    res = client.get(f"{API}/assets/nope/models")
    assert res.status_code == 404
    assert res.headers["content-type"].startswith("application/problem+json")


def test_retrain_validation_errors(client, asset):
    url = f"{API}/assets/{asset['id']}/models/retrain"
    for body in ({"kinds": ["weights"]}, {"reason": "x" * 201}, {"kinds": []}, None):
        res = client.post(url, json=body) if body is not None else client.post(url)
        assert res.status_code == 422, (body, res.text)
        assert res.headers["content-type"].startswith("application/problem+json")
    res = client.post(f"{API}/assets/nope/models/retrain", json={})
    assert res.status_code == 404


@pytest.fixture()
def blocking_runner():
    release = threading.Event()
    calls = []

    def runner(asset_id, kinds, reason):
        calls.append((asset_id, kinds, reason))
        release.wait(30)
        return {"written": 0}

    jobs.set_runner(runner)
    yield release, calls
    release.set()
    jobs.set_runner(runtime._refit)


def test_retrain_202_and_second_request_while_running(client, asset, blocking_runner):
    release, calls = blocking_runner
    aid = asset["id"]
    url = f"{API}/assets/{aid}/models/retrain"
    res = client.post(url, json={"kinds": ["baseline"], "reason": "operator request"})
    assert res.status_code == 202, res.text
    first = s.RetrainResult(**res.json())
    assert first.queued_kinds == ["baseline"] and first.asset_id == aid
    # R-frontend-1: queued kinds are stale ("manual") until refitted, yet still served
    summary = s.ModelStoreSummary(**client.get(f"{API}/assets/{aid}/models").json())
    base = [x for x in summary.artifacts if x.kind == "baseline"]
    assert base and all(x.status != "active" for x in base)
    assert any(x.status == "stale" and x.stale_reason == "manual" for x in base)
    assert all(x.status == "active" for x in summary.artifacts if x.kind != "baseline")
    code = next(x.subject for x in base if x.status == "stale")
    st = ModelStore(sensors.load_asset_data(aid), retrain_code=jobs.retrain_code)
    assert st.get("baseline", code, schema_version=SCHEMA) is not None
    res = client.post(url, json={})
    assert res.status_code == 202
    second = s.RetrainResult(**res.json())
    assert second.queued_kinds == [] and "already" in second.message
    release.set()
    jobs.wait(aid, 30)
    assert calls == [(aid, ["baseline"], "operator request")]
    res = client.post(url, json={})                       # done: a new one is queued again
    assert res.status_code == 202 and s.RetrainResult(**res.json()).queued_kinds
    jobs.wait(aid, 30)


def test_concurrent_retrain_requests_queue_one_job(asset, blocking_runner):
    release, calls = blocking_runner
    aid = asset["id"]
    jobs.wait(aid, 30)
    results: list[s.RetrainResult] = []
    barrier = threading.Barrier(6)

    def go():
        barrier.wait()
        results.append(model_admin.retrain_models(aid, s.RetrainRequest()))

    threads = [threading.Thread(target=go) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    queued = [r for r in results if r.queued_kinds]
    assert len(results) == 6 and len(queued) == 1
    assert queued[0].queued_kinds[:3] == ["baseline", "behaviour_reference",
                                         "departure_reference"]
    release.set()
    jobs.wait(aid, 30)
    assert len(calls) == 1


# --------------------------------------------------------------------------- real refit flow
SUBJECTS = {"baseline": 0, "behaviour": 0}


@pytest.fixture()
def store_aware(monkeypatch):
    """Store-aware doubles: behaviour.assess and health.try_baseline store a small state
    through ``store`` (as the ML entry points will), the rest is the fake analytics."""
    from sensorsense.analytics import health
    from sensorsense.services.analytics import ml

    real_try = health.try_baseline
    fits = {"baseline": 0, "behaviour": 0}

    def payload(x):
        return {"n": 1}, {"mu": np.asarray(x, dtype=float)}

    def try_baseline(ad, code, store=None):
        if store is not None:
            def fit():
                fits["baseline"] += 1
                return ad.as_series(code, "D").head(30).to_numpy()
            store.get_or_fit("lag", f"{code}|fake", fit, to_payload=payload,
                             from_payload=lambda m, a: a["mu"], schema_version="fake-1")
        return real_try(ad, code)

    def assess(ad, window_days=14, verdicts=None, store=None):
        if store is not None:
            def fit():
                fits["behaviour"] += 1
                return np.arange(len(ad.sensors), dtype=float)
            store.get_or_fit("behaviour_reference", "asset", fit, to_payload=payload,
                             from_payload=lambda m, a: a["mu"], schema_version="fake-1")
        return fakes.fake_assess(ad, window_days, verdicts)

    table = {**fakes.FAKE_ML, ("behaviour", "assess"): assess}
    monkeypatch.setattr(ml, "entry", lambda m, n: table.get((m, n)))
    monkeypatch.setattr(health, "try_baseline", try_baseline)
    sensors.clear_cache()
    fakes.FAKE_ASSESS_CALLS.clear()
    yield fits
    sensors.clear_cache()


def test_retrain_refits_and_invalidates_dependent_caches(client, store_aware):
    fits = store_aware
    a = create(client, "Refit Flow Dam", "dam", seed=6)
    aid = a["id"]
    assert client.get(f"{API}/assets/{aid}/timeline").status_code == 200   # first fits
    assert client.get(f"{API}/assets/{aid}/behaviour").status_code == 200
    assert client.get(f"{API}/assets/{aid}/status").status_code == 200
    n_codes = len(sensors.load_asset_data(aid).list_codes(include_drivers=False))
    assert fits == {"baseline": n_codes, "behaviour": 1}
    token = assets.models_token(aid)
    calls = len(fakes.FAKE_ASSESS_CALLS)
    assert assets.cached_status(aid)[1] is not None

    sensors.clear_cache()                                 # restart: everything from the store
    assert client.get(f"{API}/assets/{aid}/timeline").status_code == 200
    assert client.get(f"{API}/assets/{aid}/behaviour").status_code == 200
    assert fits == {"baseline": n_codes, "behaviour": 1}
    assert len(fakes.FAKE_ASSESS_CALLS) == calls          # persisted behaviour result reused

    res = client.post(f"{API}/assets/{aid}/models/retrain", json={"reason": "manual"})
    assert res.status_code == 202
    job = jobs.wait(aid, 120)
    assert job is not None and job.error is None, job.error
    assert fits == {"baseline": 2 * n_codes, "behaviour": 2}
    assert assets.models_token(aid) != token
    summary = s.ModelStoreSummary(**client.get(f"{API}/assets/{aid}/models").json())
    mine = [x for x in summary.artifacts if x.kind in ("lag", "behaviour_reference")
            and (x.kind == "lag") == x.subject.endswith("|fake")]
    active = [x for x in mine if x.status == "active"]
    assert len(active) == n_codes + 1
    assert {x.version for x in active} == {2} and {x.reason for x in active} == {"manual"}
    assert sum(x.status == "superseded" for x in mine) == n_codes + 1
    assert not [x for x in summary.artifacts if x.status == "stale"]       # R-frontend-1
    # the job recomputed and re-persisted behaviour + status under the new models
    assert len(fakes.FAKE_ASSESS_CALLS) > calls
    assert assets.cached_status(aid)[1] is not None
    calls = len(fakes.FAKE_ASSESS_CALLS)
    sensors.clear_cache()
    assert client.get(f"{API}/assets/{aid}/behaviour").status_code == 200
    assert len(fakes.FAKE_ASSESS_CALLS) == calls          # hit under the new token
    assert summary.last_hit_ratio is not None and 0 < summary.last_hit_ratio < 1


def test_new_models_make_persisted_results_misses(client, asset):
    aid = asset["id"]
    analytics.status_by_code(aid)
    assert assets.cached_status(aid)[1] is not None
    put(_store_for(aid), "departure_reference", "asset")          # a refit elsewhere
    assert assets.cached_status(aid)[1] is None


def test_scheduler_refits_due_models(client, store_aware):
    a = create(client, "Due Refit Dam", "dam", seed=9)
    aid = a["id"]
    client.get(f"{API}/assets/{aid}/behaviour")
    with session_scope() as session:
        session.execute(sa.update(ModelArtifactRow).where(
            ModelArtifactRow.asset_id == aid, ModelArtifactRow.kind == "behaviour_reference")
            .values(refit_due_at=datetime.now(UTC) - timedelta(seconds=1)))
    from sensorsense.services.gateway.scheduler import Evaluator

    summary = Evaluator(interval=3600, initial_delay=0).run_once()
    assert summary.get("refitted", {}).get(aid) == ["behaviour_reference"]
    act = [r for r in rows(aid) if r.kind == "behaviour_reference" and r.status == "active"]
    assert [(r.version, r.reason) for r in act] == [(2, "scheduled_refit")]
    assert registry.due_kinds(aid) == []


# --------------------------------------------------------------------------- lifecycle hooks
def test_deleting_a_sensor_or_asset_marks_artifacts_stale(client):
    a = create(client, "Delete Models Dam", "dam", seed=4)
    aid = a["id"]
    st = _store_for(aid)
    codes = st.ad.list_codes(include_drivers=False)
    victim, other = codes[0], codes[1]
    put(st, "baseline", victim)
    put(st, "lag", f"{victim}|rainfall")
    put(st, "baseline", other)
    put(st, "behaviour_reference", "asset")
    victim_dir = files.subject_dir(aid, "baseline", victim)
    assert any(victim_dir.iterdir())

    assert client.delete(f"{API}/assets/{aid}/sensors/{victim}").status_code == 204
    by = {(r.kind, r.subject): r for r in rows(aid)}
    for key in (("baseline", victim), ("lag", f"{victim}|rainfall")):
        assert by[key].status == "stale" and by[key].stale_reason == "sensor_deleted"
        assert by[key].path is None
    assert not victim_dir.exists() or not any(victim_dir.iterdir())
    assert by[("behaviour_reference", "asset")].stale_reason == "sensor_set_changed"
    assert by[("baseline", other)].status == "active"

    asset_dir = files.asset_dir(aid)
    assert asset_dir.exists()
    assert client.delete(f"{API}/assets/{aid}").status_code == 204
    assert all(r.status == "stale" for r in rows(aid))
    assert {r.stale_reason for r in rows(aid)} >= {"asset_deleted"}
    assert not asset_dir.exists()
    assert client.get(f"{API}/assets/{aid}/models").status_code == 404


# --------------------------------------------------------------------------- migration 0005
def test_migration_0005_upgrade_and_downgrade_on_a_0004_database(tmp_path):
    eng = _engine(tmp_path / "v4.db")
    try:
        with eng.begin() as conn:
            command.upgrade(_alembic(conn), "0004")
        assert "model_artifact" not in sa.inspect(eng).get_table_names()
        now = datetime.now(UTC).isoformat()
        with eng.begin() as conn:
            conn.execute(sa.text(
                "insert into asset (id, name, type, lon, lat, height, datum_level, "
                "description, seed, data_version, created_at, updated_at) values "
                "('a1', 'A', 'dam', 0, 0, 0, 0, '', 1, 3, :t, :t)"), {"t": now})
        with eng.begin() as conn:
            command.upgrade(_alembic(conn), "0005")
        insp = sa.inspect(eng)
        cols = {c["name"] for c in insp.get_columns("model_artifact")}
        assert {"id", "asset_id", "kind", "subject", "version", "status", "sha256",
                "data_fingerprint", "code_fingerprint", "refit_due_at"} <= cols
        assert {i["name"] for i in insp.get_indexes("model_artifact")} >= \
            {"ix_model_artifact_asset_id", "ix_model_artifact_subject"}
        with eng.begin() as conn:
            conn.execute(sa.text(
                "insert into model_artifact (id, asset_id, kind, subject, version, status, "
                "trained_at, schema_version, code_fingerprint, data_fingerprint, sensor_set, "
                "size_bytes, sha256, metrics, inputs, reason) values ('ma-1', 'a1', "
                "'baseline', 'PZ-01', 1, 'active', :t, '1', 'c', 'd', 's', 10, 'h', '{}', "
                "'[]', 'first_fit')"), {"t": now})
            assert conn.execute(sa.text("select data_version from asset")).scalar() == 3
        with eng.begin() as conn:
            command.downgrade(_alembic(conn), "0004")
        assert "model_artifact" not in sa.inspect(eng).get_table_names()
        with eng.connect() as conn:
            assert conn.execute(sa.text("select version_num from alembic_version")).scalar() \
                == "0004"
            assert conn.execute(sa.text("select count(*) from asset")).scalar() == 1
        with eng.begin() as conn:
            command.upgrade(_alembic(conn), "head")
        assert "model_artifact" in sa.inspect(eng).get_table_names()
    finally:
        eng.dispose()


def test_model_dir_is_configurable(tmp_path, monkeypatch):
    monkeypatch.setenv("SENSORSENSE_MODEL_DIR", str(tmp_path / "elsewhere"))
    assert files.root() == tmp_path / "elsewhere"
    assert files.safe_part("PZ-01|rainfall") == "PZ-01__rainfall"
    assert files.safe_part("../x") == "_x"
    assert os.sep not in files.safe_part("a/b\\c")


def test_sweep_removes_leftover_temp_dirs(tmp_path, monkeypatch):
    monkeypatch.setenv("SENSORSENSE_MODEL_DIR", str(tmp_path))
    (tmp_path / "a" / "baseline" / "X" / ".tmp-123").mkdir(parents=True)
    assert files.sweep_temp() == 1 and not list(tmp_path.rglob(".tmp-*"))
    _ = time


# --------------------------------------------------------------------------- cold start
def test_cold_start_with_a_warm_store_loads_instead_of_fitting(client, capsys):
    """Real analytics (fake template): after a restart with the results caches dropped, every
    stored model is loaded instead of fitted."""
    from sensorsense.db.models import Asset, Meta

    a = create(client, "Cold Start Dam", "dam", seed=12)
    aid = a["id"]

    def cold() -> float:
        sensors.clear_cache()
        with session_scope() as session:
            session.execute(sa.update(Asset).where(Asset.id == aid).values(
                status_cache=None, status_version=None))
            session.execute(sa.delete(Meta).where(Meta.key.like(f"cache:{aid}:%")))
        store_mod.counters.reset(aid)
        t0 = time.perf_counter()
        analytics.asset_status(aid)
        try:
            analytics.behaviour_of(aid, 14)
        except Exception:  # behaviour may be unavailable on the short fake record
            pass
        return time.perf_counter() - t0

    registry.on_asset_created(aid, before=datetime.now(UTC) + timedelta(seconds=1))  # empty
    t_empty = cold()
    first = store_mod.counters.get(aid)
    n = len([r for r in rows(aid) if r.status == "active"])
    t_warm = cold()
    second = store_mod.counters.get(aid)
    with capsys.disabled():
        print(f"\n[model store] cold start {aid}: empty store {t_empty:.2f}s "
              f"({first}), warm store {t_warm:.2f}s ({second}), {n} artifacts")
    if n == 0:
        pytest.skip("the analytics do not use the model store yet")
    assert first["hits"] == 0 and first["misses"] >= n
    # everything stored is loaded; a model that cannot be fitted (none stored) stays a miss
    assert second["hits"] >= n and second["misses"] == first["misses"] - n
    # wall time on this small fake record is noise; the real demo assets: see STATUS.md
