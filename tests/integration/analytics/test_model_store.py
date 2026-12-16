"""Model store (analytics side): fit/apply split, safe payloads, store protocol.

- payload round trips are exact (meta JSON + npz arrays, allow_pickle=False)
- results loaded from a store equal freshly fitted ones on every demo asset type (seed 7)
- a miss puts once per subject; a second run is hits only
- UMAP-lite transform after loading matches
- schema-version / input / training-data mismatches are misses
"""

import json

import numpy as np
import pandas as pd
import pytest

from sensorsense.analytics import baseline, behaviour, explain
from sensorsense.analytics import store as ms
from sensorsense.analytics.accessor import AssetData
from sensorsense.analytics.umap_lite import UMAPLite
from sensorsense.validation.analytics import generate

TYPES = ["dam", "mine", "lake", "metro_station", "airport"]


def _js(obj):
    return json.loads(json.dumps(obj, default=str))


def _close(a, b, path="", tol=1e-9) -> list[str]:
    """Differences between two JSON trees (floats within ``tol``)."""
    out: list[str] = []
    if isinstance(a, dict) and isinstance(b, dict):
        if set(a) != set(b):
            return [f"{path}: keys {sorted(set(a) ^ set(b))}"]
        for k in a:
            out += _close(a[k], b[k], f"{path}/{k}", tol)
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return [f"{path}: len {len(a)} != {len(b)}"]
        for i, (x, y) in enumerate(zip(a, b, strict=True)):
            out += _close(x, y, f"{path}[{i}]", tol)
    elif isinstance(a, float) or isinstance(b, float):
        if not (a == b or abs(float(a) - float(b)) <= tol or (a != a and b != b)):
            out.append(f"{path}: {a} != {b}")
    elif a != b:
        out.append(f"{path}: {a!r} != {b!r}")
    return out


def _payload_equal(p1, p2) -> bool:
    (m1, a1), (m2, a2) = p1, p2
    if json.dumps(m1, sort_keys=True) != json.dumps(m2, sort_keys=True) or set(a1) != set(a2):
        return False
    return all(a1[k].dtype == a2[k].dtype and a1[k].shape == a2[k].shape
               and np.array_equal(a1[k], a2[k], equal_nan=a1[k].dtype.kind == "f")
               for k in a1)


@pytest.fixture(scope="module")
def dam_store(dam):
    """Dam, seed 7: a fresh accessor assessed against an empty store (all kinds put)."""
    _, gen = dam
    st = ms.InMemoryModelStore()
    ad = AssetData.from_generated(gen, "dam-7")
    result = behaviour.assess(ad, store=st)
    return gen, st, result


# =========================================================================== protocol
def test_in_memory_store_implements_protocol():
    assert isinstance(ms.InMemoryModelStore(), ms.ModelStoreProtocol)


def test_payload_arrays_are_numeric_and_meta_json_safe(dam_store):
    _, st, _ = dam_store
    for kind, subject in st.keys():
        meta, arrays = st.raw(kind, subject)
        json.dumps(meta, allow_nan=False)
        assert all(a.dtype.kind in ms.ALLOWED_DTYPES for a in arrays.values()), kind
        assert set(meta["arrays"]) == set(arrays)
    with pytest.raises(TypeError):
        ms.check_arrays({"x": np.array(["a", "b"], dtype=object)})
    with pytest.raises(ValueError):
        ms.json_safe({"x": float("nan")})


def test_kinds_and_subjects(dam_store, dam):
    ad = dam[0]
    _, st, _ = dam_store
    keys = st.keys()
    assert ("behaviour_reference", "asset") in keys
    assert ("departure_reference", "asset") in keys
    base = {s for k, s in keys if k == "baseline"}
    assert base and base <= set(ms.subjects(ad, "baseline"))
    assert ms.asset_subject(14) == "asset" and ms.asset_subject(30) == "asset@w30"


# =========================================================================== round trips
@pytest.mark.parametrize("kind", ["baseline", "behaviour_reference", "departure_reference"])
def test_payload_round_trip_is_exact(dam_store, kind):
    """stored payload -> state -> payload is bit-identical (meta and arrays)."""
    _, st, _ = dam_store
    module = {"baseline": baseline, "behaviour_reference": behaviour,
              "departure_reference": explain}[kind]
    subject = next(s for k, s in st.keys() if k == kind)
    meta, arrays = st.raw(kind, subject)
    state = module.state_from_payload(meta["state"], arrays)
    body2, arrays2 = module.state_to_payload(state)
    wrapped = ms.wrap(kind, subject, {"schema_version": meta["schema_version"],
                                      "key": meta["fingerprint_key"], "hyper": meta["hyper"],
                                      "inputs": meta["inputs"]},
                      body2, arrays2, meta["train_window"], meta["metrics"])
    assert _payload_equal((meta, arrays), wrapped)
    # and through a second serialisation
    st2 = ms.InMemoryModelStore()
    st2.put(kind, subject, wrapped, meta["train_window"], meta["metrics"])
    assert _payload_equal(st2.raw(kind, subject), (meta, arrays))


def test_baseline_state_round_trip_reproduces_fit(dam):
    ad, gen = dam
    code = "PZ-01"
    state = baseline.fit_state(ad, code)
    body, arrays = baseline.state_to_payload(state)
    st = ms.InMemoryModelStore()
    inputs = baseline.fingerprint_inputs(ad, code)
    st.put("baseline", code, ms.wrap("baseline", code, inputs, body, arrays), {}, {})
    meta, arr = st.raw("baseline", code)
    loaded = baseline.state_from_payload(meta["state"], arr)
    fresh = baseline.fit_baseline(ad, code)
    applied = baseline.apply_state(AssetData.from_generated(gen, "x"), loaded)
    pd.testing.assert_frame_equal(applied.frame, fresh.frame, check_exact=True)
    assert (applied.residual_sigma, applied.residual_rho, applied.r2_reference,
            applied.reference_end) == (fresh.residual_sigma, fresh.residual_rho,
                                       fresh.r2_reference, fresh.reference_end)
    pd.testing.assert_series_equal(baseline.cv_from_state(ad, loaded),
                                   baseline.cv_residuals(ad, code), check_exact=True)


def test_umap_lite_transform_after_loading_matches():
    rng = np.random.default_rng(3)
    X = np.r_[rng.normal(0, 1, (120, 6)), rng.normal(4, 1, (80, 6))]
    Xn = rng.normal(2, 2, (60, 6))
    fitted = UMAPLite(n_neighbors=15, random_state=0).fit(X)
    meta, arrays = fitted.to_state()
    st = ms.InMemoryModelStore()
    st.put("t", "s", ({"state": json.loads(json.dumps(meta))}, arrays), {}, {})
    m2, a2 = st.raw("t", "s")
    loaded = UMAPLite.from_state(m2["state"], a2)
    assert np.array_equal(loaded.transform(Xn), fitted.transform(Xn))
    assert np.array_equal(loaded.embedding_, fitted.embedding_)


def test_behaviour_umap_from_store_matches(dam_store, dam_behaviour):
    """The stored UMAP-lite training state places the asset's windows where a fresh fit does."""
    _, st, result = dam_store
    meta, arrays = st.raw("behaviour_reference", "asset")
    state = behaviour.state_from_payload(meta["state"], arrays)
    assert state.umap is not None
    assert _close(_js(result["embeddings"]["umap"]),
                  _js(dam_behaviour["embeddings"]["umap"])) == []


# =========================================================================== hits and misses
def test_miss_puts_once_per_subject_and_second_run_only_hits(dam_store):
    gen, st, _ = dam_store
    puts = [(k, s) for op, k, s in st.calls if op == "put"]
    assert len(puts) == len(set(puts)) == len(st.keys())
    st.reset_calls()
    behaviour.assess(AssetData.from_generated(gen, "dam-7"), store=st)
    assert st.count("put") == 0 and st.count("miss") == 0
    assert st.count("hit") == len(st.keys())


@pytest.mark.parametrize("asset_type", TYPES)
def test_loaded_results_equal_fresh_fits(asset_type, dam, dam_behaviour):
    """assess with a cold store (fit + put) and with a warm store (load) equals the
    in-memory assessment, on every demo asset type (seed 7)."""
    if asset_type == "dam":
        gen, plain = dam[1], dam_behaviour
    else:
        ad, gen = generate(asset_type, 7)
        plain = behaviour.assess(ad)
    st = ms.InMemoryModelStore()
    aid = f"{asset_type}-7"                 # warning ids hash the asset id
    cold = behaviour.assess(AssetData.from_generated(gen, aid), store=st)
    assert st.count("put") >= 3
    st.reset_calls()
    warm = behaviour.assess(AssetData.from_generated(gen, aid), store=st)
    assert st.count("put") == 0 and st.count("hit") == len(st.keys())
    assert _close(_js(plain), _js(cold)) == []
    assert _close(_js(plain), _js(warm)) == []


# =========================================================================== validity
def _baseline_hit(gen, st, code) -> bool:
    st.reset_calls()
    baseline.baseline_state(AssetData.from_generated(gen, "x"), code, st)
    return st.count("hit", "baseline") == 1 and st.count("put", "baseline") == 0


def test_schema_version_mismatch_is_a_miss(dam):
    gen = dam[1]
    st = ms.InMemoryModelStore()
    baseline.baseline_state(AssetData.from_generated(gen, "x"), "PZ-01", st)
    assert _baseline_hit(gen, st, "PZ-01")
    meta, arrays = st.raw("baseline", "PZ-01")
    st.replace("baseline", "PZ-01", ({**meta, "schema_version": meta["schema_version"] + 1},
                                     arrays))
    assert not _baseline_hit(gen, st, "PZ-01")
    assert st.count("put", "baseline") == 1          # refitted and stored again
    assert _baseline_hit(gen, st, "PZ-01")


def test_schema_version_mismatch_in_check_payload(dam_store, dam):
    ad = dam[0]
    _, st, _ = dam_store
    meta, arrays = st.raw("behaviour_reference", "asset")
    inputs = behaviour.behaviour_inputs(ad)
    assert ms.check_payload(ad, (meta, arrays), inputs) is None
    bad = {**meta, "schema_version": behaviour.SCHEMA_VERSION + 1}
    assert ms.check_payload(ad, (bad, arrays), inputs) == "schema_changed"
    assert ms.check_payload(ad, (meta, arrays), {**inputs, "key": "other"}) == "inputs_changed"
    arrays2 = dict(arrays)
    arrays2.pop(next(iter(arrays2)))
    assert ms.check_payload(ad, (meta, arrays2), inputs) == "arrays_mismatch"


def test_changed_training_data_is_a_miss_but_later_readings_are_not(dam):
    gen = dam[1]
    code = "PZ-01"
    st = ms.InMemoryModelStore()
    ad = AssetData.from_generated(gen, "x")
    state = baseline.baseline_state(ad, code, st)
    payload = st.raw("baseline", code)
    inputs = baseline.fingerprint_inputs(ad, code)
    assert ms.check_payload(ad, payload, inputs) is None

    def variant(edit) -> AssetData:
        frames = {c: edit(c, df.copy()) for c, df in ad._frames.items()}
        return AssetData(ad.asset_id, ad.asset_type, ad.sensors.values(), frames)

    # a reading inside the training window changed -> stale
    inside = state.reference_end - pd.Timedelta(days=30)

    def bump(c, df):
        if c == code:
            df.loc[(df["timestamp"] - inside).abs().idxmin(), "value"] += 1.0
        return df
    assert ms.check_payload(variant(bump), payload, inputs) == "training_data_changed"

    # readings after the window removed (= appended later) -> still valid, same model
    cut = state.reference_end + pd.Timedelta(days=200)
    short = variant(lambda c, df: df[df["timestamp"] < cut].reset_index(drop=True))
    assert ms.check_payload(short, payload, inputs) is None
    st.reset_calls()
    loaded = baseline.baseline_state(short, code, st)
    assert st.count("hit") == 1 and loaded.reference_end == state.reference_end


def test_unreadable_payload_is_a_miss(dam):
    gen = dam[1]
    st = ms.InMemoryModelStore()
    baseline.baseline_state(AssetData.from_generated(gen, "x"), "PZ-01", st)
    meta, arrays = st.raw("baseline", "PZ-01")
    state = dict(meta["state"])
    state.pop("cols")
    st.replace("baseline", "PZ-01", ({**meta, "state": state}, arrays))
    assert not _baseline_hit(gen, st, "PZ-01")


def test_store_none_is_the_in_memory_fit(dam, dam_behaviour):
    """Without a store nothing is attached and the memoised result is the plain fit."""
    ad = dam[0]
    assert ad.model_store is None
    assert behaviour.assess(ad) is dam_behaviour
