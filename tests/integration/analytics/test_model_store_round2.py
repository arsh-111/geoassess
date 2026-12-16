"""Model store round 2 (analytics side).

- KIND_MODULES lists every analytics module each kind's fit imports (transitively)
- lag (kind ``lag``, subject ``SENSOR|driver``): exact payload round trip including the
  LightGBM booster text; results loaded from a store equal fresh fits
- forecast (kind ``forecast``): exact round trip; loaded equals fresh with no new data; the
  refit-due rule (7 days of new data); between refits the stored model is applied to the
  latest data
- results_cache hook of behaviour.assess / alerts.alert_history: filled once, then hit
"""

import ast
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from sensorsense.analytics import alerts, behaviour, lag, qra, synthesis
from sensorsense.analytics import baseline as baseline_mod
from sensorsense.analytics import store as ms
from sensorsense.analytics.accessor import AssetData
from sensorsense.contracts import schemas

ANALYTICS = Path(ms.__file__).resolve().parent
CODE, DRIVER = "PZ-03", "water_level"


def _js(obj):
    return json.loads(json.dumps(obj, default=str))


def _payload_equal(p1, p2) -> bool:
    (m1, a1), (m2, a2) = p1, p2
    if json.dumps(m1, sort_keys=True) != json.dumps(m2, sort_keys=True) or set(a1) != set(a2):
        return False
    return all(a1[k].dtype == a2[k].dtype and a1[k].shape == a2[k].shape
               and np.array_equal(a1[k], a2[k], equal_nan=a1[k].dtype.kind == "f")
               for k in a1)


def _variant(ad: AssetData, edit) -> AssetData:
    frames = {c: edit(c, df.copy()) for c, df in ad._frames.items()}
    return AssetData(ad.asset_id, ad.asset_type, ad.sensors.values(), frames)


def _cut(ad: AssetData, days: int) -> AssetData:
    """Readings before (last day - ``days``) only: as if the later ones had not arrived yet."""
    cut = ad.data_range()[1].normalize() - pd.Timedelta(days=days)
    return _variant(ad, lambda c, df: df[df["timestamp"] < cut].reset_index(drop=True))


# =========================================================================== KIND_MODULES
def _imports(module: str) -> set[str]:
    """Analytics modules ``module`` imports (module level and inside functions)."""
    tree = ast.parse((ANALYTICS / f"{module}.py").read_text(encoding="utf-8"))
    out: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if node.level == 1:
                if node.module:
                    out.add(node.module.split(".")[0])
                else:                                       # from . import store as ms
                    out |= {a.name for a in node.names}
            elif node.level == 0 and (node.module or "").startswith("sensorsense.analytics"):
                parts = node.module.split(".")
                out |= {parts[2]} if len(parts) > 2 else {a.name for a in node.names}
        elif isinstance(node, ast.Import):
            for a in node.names:
                parts = a.name.split(".")
                if parts[:2] == ["sensorsense", "analytics"] and len(parts) > 2:
                    out.add(parts[2])
    return {m for m in out if (ANALYTICS / f"{m}.py").exists()}


def _closure(root: str) -> set[str]:
    seen, todo = set(), [root]
    while todo:
        m = todo.pop()
        if m not in seen:
            seen.add(m)
            todo += sorted(_imports(m))
    return seen


def test_kind_modules_cover_every_kind_and_exist():
    assert set(ms.KIND_MODULES) == set(ms.KINDS) == set(ms.KIND_ROOTS)
    for kind, files in ms.KIND_MODULES.items():
        assert files == sorted(set(files)), kind
        assert all((ANALYTICS / f).is_file() for f in files), kind
        assert ms.kind_modules(kind) == files
    with pytest.raises(ValueError):
        ms.kind_modules("nope")


@pytest.mark.parametrize("kind", ms.KINDS)
def test_kind_modules_list_every_module_the_fit_imports(kind):
    """Every analytics module reachable by imports from the kind's fit module is listed."""
    needed = {f"{m}.py" for m in _closure(ms.KIND_ROOTS[kind])}
    missing = needed - set(ms.KIND_MODULES[kind])
    assert not missing, f"{kind}: KIND_MODULES misses {sorted(missing)}"
    unused = set(ms.KIND_MODULES[kind]) - needed
    assert not unused, f"{kind}: KIND_MODULES lists unused {sorted(unused)}"


def test_kind_modules_baseline_does_not_depend_on_explain():
    assert "explain.py" not in ms.KIND_MODULES["baseline"]
    assert "explain.py" in ms.KIND_MODULES["departure_reference"]
    assert "lag.py" not in ms.KIND_MODULES["forecast"]


# =========================================================================== lag
@pytest.fixture(scope="module")
def lag_store(dam):
    st = ms.InMemoryModelStore()
    ad = AssetData.from_generated(dam[1], "lag")
    result = lag.analyze_lag(ad, CODE, DRIVER, store=st)
    return st, ad, result


def test_lag_puts_once_with_subject_and_window(lag_store):
    st, ad, result = lag_store
    assert st.keys() == [("lag", f"{CODE}|{DRIVER}")]
    assert st.count("put") == 1 and st.count("miss") == 1
    meta, arrays = st.raw("lag", f"{CODE}|{DRIVER}")
    tw = meta["train_window"]
    assert tw["inputs"] == lag.inputs_of(ad, CODE, DRIVER)
    assert pd.Timestamp(tw["end"]) == ad.data_range()[1].normalize()
    assert set(arrays) == {"booster_lightgbm", *(f"boots_{m}" for m in lag.BOOT_N)}
    assert arrays["booster_lightgbm"].dtype == np.uint8
    schemas.LagResult.model_validate(result)


def test_lag_payload_round_trip_is_exact(lag_store):
    st, _, _ = lag_store
    raw = st.raw("lag", f"{CODE}|{DRIVER}")
    state = lag.state_from_payload(raw[0]["state"], raw[1])
    body, arrays = lag.state_to_payload(state)
    assert _payload_equal((raw[0]["state"], raw[1]), (body, arrays))


def test_lag_booster_round_trip(lag_store, dam):
    """The stored booster text is the fitted model: same text, same predictions, same lag."""
    import lightgbm as lgb

    st, ad, result = lag_store
    fresh = lag.fit_state(AssetData.from_generated(dam[1], "fresh"), CODE, DRIVER)
    raw = st.raw("lag", f"{CODE}|{DRIVER}")
    stored = lag.state_from_payload(raw[0]["state"], raw[1])
    assert stored.booster == fresh.booster
    b_stored = ms.booster_from_array(raw[1]["booster_lightgbm"])
    b_fresh = lgb.Booster(model_str=fresh.booster)
    assert b_stored.model_to_string() == fresh.booster
    X = np.random.default_rng(1).normal(size=(200, b_fresh.num_feature()))
    assert np.array_equal(b_stored.predict(X), b_fresh.predict(X))
    L = lag.SETTINGS[DRIVER].max_lag
    assert lag.booster_lag(b_stored, L) == result["methods"]["lightgbm"]["lag"]
    for m in lag.BOOT_N:
        assert np.array_equal(stored.boots[m], fresh.boots[m])


def test_lag_loaded_equals_fresh_and_hits(lag_store, dam):
    st, _, result = lag_store
    st.reset_calls()
    ad = AssetData.from_generated(dam[1], "again")
    loaded = lag.analyze_lag(ad, CODE, DRIVER, store=st)
    assert st.count("hit") == 1 and st.count("put") == 0
    fresh = lag.analyze_lag(AssetData.from_generated(dam[1], "nostore"), CODE, DRIVER)
    assert _js(loaded) == _js(fresh) == _js(result)


def test_lag_store_none_attaches_nothing(dam):
    ad = AssetData.from_generated(dam[1], "plain")
    lag.analyze_lag(ad, CODE, "rainfall")
    assert ad.model_store is None


# =========================================================================== forecast
@pytest.fixture(scope="module")
def fc_store(dam):
    st = ms.InMemoryModelStore()
    ad = AssetData.from_generated(dam[1], "fc")
    result = qra.forecast(ad, CODE, 72, store=st)
    return st, ad, result


def test_forecast_puts_with_refit_rule(fc_store):
    st, ad, result = fc_store
    assert st.keys() == [("forecast", CODE)]
    meta, arrays = st.raw("forecast", CODE)
    tw = meta["train_window"]
    assert tw["refit_after_days"] == 7 == ms.REFIT_AFTER_NEW_DAYS["forecast"]
    end = pd.Timestamp(tw["end"])
    assert end == ad.data_range()[1].normalize()
    assert pd.Timestamp(tw["refit_due_at"]) == end + pd.Timedelta(days=7)
    assert tw["inputs"] == qra.inputs_of(ad, CODE)
    assert arrays["qra_coef"].shape == (len(qra.HORIZONS), len(qra.QUANTILES), 4)
    assert arrays["booster_lightgbm"].dtype == np.uint8
    schemas.Forecast.model_validate(result)


def test_forecast_payload_round_trip_is_exact(fc_store):
    st, _, _ = fc_store
    raw = st.raw("forecast", CODE)
    state = qra.state_from_payload(raw[0]["state"], raw[1])
    assert _payload_equal((raw[0]["state"], raw[1]), qra.state_to_payload(state))


def test_forecast_loaded_equals_fresh_without_new_data(fc_store, dam):
    st, _, result = fc_store
    st.reset_calls()
    loaded = qra.forecast(AssetData.from_generated(dam[1], "again"), CODE, 72, store=st)
    assert st.count("hit") == 1 and st.count("put") == 0
    fresh = qra.forecast(AssetData.from_generated(dam[1], "nostore"), CODE, 72)
    assert _js(loaded) == _js(fresh) == _js(result)
    # the member booster survives the text round trip exactly
    raw = st.raw("forecast", CODE)
    stored = qra.state_from_payload(raw[0]["state"], raw[1])
    pipe = qra.fit_pipeline(AssetData.from_generated(dam[1], "pipe"), CODE)
    assert stored.booster == pipe["model"].booster_.model_to_string()


def test_refit_due_rule():
    tw = {"end": "2025-03-01T00:00:00"}
    assert not ms.refit_due("forecast", tw, pd.Timestamp("2025-03-07T23:00"))
    assert ms.refit_due("forecast", tw, pd.Timestamp("2025-03-08T00:00"))
    assert ms.refit_due("forecast", tw, pd.Timestamp("2025-04-01"))
    assert not ms.refit_due("baseline", tw, pd.Timestamp("2026-01-01"))    # backend cadence
    assert not ms.refit_due("forecast", None, pd.Timestamp("2026-01-01"))
    out = ms.with_refit_rule("forecast", {**tw, "inputs": []})
    assert out["refit_after_days"] == 7 and out["refit_due_at"] == "2025-03-08T00:00:00"
    assert ms.with_refit_rule("lag", tw) == tw


def test_forecast_applies_stored_model_between_refits_and_refits_when_due(dam):
    full = AssetData.from_generated(dam[1], "full")
    last = full.data_range()[1]

    # fitted 3 days before the latest data: not due -> loaded and applied to the latest data
    st = ms.InMemoryModelStore()
    qra.forecast(_cut(full, 3), CODE, 72, store=st)
    st.reset_calls()
    ad = AssetData.from_generated(dam[1], "full")
    out = qra.forecast(ad, CODE, 72, store=st)
    assert st.count("hit") == 1 and st.count("put") == 0
    origin = pd.Timestamp(out["origin"])
    origin = origin.tz_convert("UTC").tz_localize(None) if origin.tzinfo else origin
    assert origin > last - pd.Timedelta(days=1)                            # latest origin
    stored = qra.forecast_state(ad, CODE, store=st)
    fresh = qra.fit_state(AssetData.from_generated(dam[1], "fresh"), CODE)
    assert pd.Timestamp(stored.train_end) < pd.Timestamp(fresh.train_end)  # the older model

    # fitted 10 days before: due (>= 7 days of new data) -> refitted and put
    st = ms.InMemoryModelStore()
    qra.forecast(_cut(full, 10), CODE, 72, store=st)
    st.reset_calls()
    ad = AssetData.from_generated(dam[1], "full")
    out = qra.forecast(ad, CODE, 72, store=st)
    assert st.count("hit") == 1 and st.count("put") == 1
    meta, _ = st.raw("forecast", CODE)
    assert pd.Timestamp(meta["train_window"]["end"]) == last.normalize()
    assert _js(out) == _js(qra.forecast(AssetData.from_generated(dam[1], "n"), CODE, 72))


def test_synthesis_uses_stored_lag_and_forecast(dam):
    st = ms.InMemoryModelStore()
    first = synthesis.synthesize(AssetData.from_generated(dam[1], "s1"), CODE, store=st)
    kinds = {k for k, _ in st.keys()}
    assert {"lag", "forecast"} <= kinds
    st.reset_calls()
    again = synthesis.synthesize(AssetData.from_generated(dam[1], "s2"), CODE, store=st)
    assert st.count("put") == 0 and st.count("hit", "lag") >= 1 \
        and st.count("hit", "forecast") == 1
    assert _js(first) == _js(again)
    schemas.AnalysisSynthesis.model_validate(again)


# =========================================================================== results cache
class CountingCache:
    def __init__(self):
        self.data: dict = {}
        self.gets = self.hits = self.puts = 0

    def get(self, key):
        self.gets += 1
        v = self.data.get(key)
        self.hits += v is not None
        return None if v is None else json.loads(v)

    def put(self, key, value):
        self.puts += 1
        self.data[key] = json.dumps(value, allow_nan=False)        # must be JSON-safe


def test_results_cache_protocol():
    assert isinstance(CountingCache(), ms.ResultsCacheProtocol)


def test_daily_status_json_round_trip_is_exact(dam):
    ad = dam[0]
    for code in ad.list_codes(include_drivers=True):
        st = alerts._daily_status(ad, code)
        back = alerts.status_from_json(json.loads(json.dumps(alerts.status_to_json(st))))
        if st.empty:
            assert back.empty
            continue
        pd.testing.assert_frame_equal(back, st, check_freq=False)


def test_assess_results_cache_filled_once_then_hit(dam):
    gen = dam[1]
    store = ms.InMemoryModelStore()
    cache = CountingCache()
    first = behaviour.assess(AssetData.from_generated(gen, "c"), store=store,
                             results_cache=cache)
    n = cache.puts
    assert n > 0 and cache.hits == 0 and cache.gets == n
    assert all(k.startswith("alerts.daily_status/") for k in cache.data)

    cache.gets = cache.hits = cache.puts = 0
    ad = AssetData.from_generated(gen, "c")
    second = behaviour.assess(ad, store=store, results_cache=cache)
    assert cache.puts == 0 and cache.hits == cache.gets == n
    assert ad.results_cache is cache
    assert _js(first) == _js(second)

    # alert history on a third accessor: all replays hit
    cache.gets = cache.hits = cache.puts = 0
    third = AssetData.from_generated(gen, "c")
    third.model_store = store
    hist = alerts.alert_history(third, results_cache=cache)
    assert cache.puts == 0 and cache.hits == cache.gets > 0
    plain = AssetData.from_generated(gen, "c")
    plain.model_store = store
    assert _js(hist) == _js(alerts.alert_history(plain))


def test_daily_status_key_tracks_readings(dam):
    gen = dam[1]
    a = AssetData.from_generated(gen, "k1")
    key = alerts.daily_status_key(a, CODE)
    assert key == alerts.daily_status_key(AssetData.from_generated(gen, "k2"), CODE)
    b = _cut(a, 5)
    assert alerts.daily_status_key(b, CODE) != key


def test_no_results_cache_changes_nothing(dam):
    ad = AssetData.from_generated(dam[1], "none")
    st = alerts.daily_status(ad, CODE)
    assert getattr(ad, "results_cache", None) is None
    pd.testing.assert_frame_equal(st, alerts._daily_status(dam[0], CODE))


# =========================================================================== malformed payloads
# A stored state that is truncated, inconsistent or garbage (e.g. written by a test double or
# a broken store) must be a miss: refitted and put again, never a crash.
FINITE_ARRAY = {"baseline": "coef", "lag": "boots_dtw", "forecast": "qra_coef",
                "behaviour_reference": "m0.loadings", "departure_reference": "ref_scores"}
DROP_ARRAY = {"baseline": "feat_std", "lag": "booster_lightgbm", "forecast": "aci_scores_3",
              "behaviour_reference": "umap.X", "departure_reference": "init_med"}
STATE_KEY = {"baseline": "intercept", "lag": "methods", "forecast": "m50",
             "behaviour_reference": "pca_k", "departure_reference": "threshold"}
CORRUPTIONS = ("drop_array", "bad_shape", "nan", "drop_state_key", "garbage_state",
               "none_array")


def _corrupt(payload, kind: str, mode: str):
    meta, arrays = payload
    meta = json.loads(json.dumps(meta))
    arrays = dict(arrays)
    manifest = meta["arrays"]
    if mode == "drop_array":
        name = DROP_ARRAY[kind]
        del arrays[name]
        del manifest[name]
    elif mode == "bad_shape":                       # consistent manifest, wrong shape
        name = FINITE_ARRAY[kind]
        arrays[name] = np.asarray(arrays[name]).ravel()[:1].copy()
        manifest[name] = [str(arrays[name].dtype), list(arrays[name].shape)]
    elif mode == "nan":
        name = FINITE_ARRAY[kind]
        a = np.asarray(arrays[name], dtype=float).copy()
        a.flat[0] = np.nan
        arrays[name] = a
    elif mode == "drop_state_key":
        meta["state"].pop(STATE_KEY[kind])
    elif mode == "garbage_state":
        meta["state"] = "garbage"
    elif mode == "none_array":
        arrays[DROP_ARRAY[kind]] = None
    return meta, arrays


class GarbageStore(ms.InMemoryModelStore):
    """Serves one corrupted payload for (kind, subject) once, then behaves normally."""

    def __init__(self, base: ms.InMemoryModelStore, kind: str, subject: str, bad):
        super().__init__()
        self._items = dict(base._items)
        self.bad = {(kind, subject): bad}

    def get(self, kind, subject, fingerprint_inputs):
        bad = self.bad.pop((kind, subject), None)
        if bad is not None:
            self.calls.append(("hit", kind, subject))
            return bad
        return super().get(kind, subject, fingerprint_inputs)


@pytest.fixture(scope="module")
def full_store(dam, lag_store, fc_store):
    """A valid artifact of every kind for the dam (seed 7)."""
    st = ms.InMemoryModelStore()
    ad = AssetData.from_generated(dam[1], "g")
    behaviour.assess(ad, store=st)
    for src in (lag_store[0], fc_store[0]):
        st._items.update(src._items)
    return st


def _run(kind: str, gen, store) -> None:
    ad = AssetData.from_generated(gen, "g")
    if kind == "baseline":
        baseline_mod.baseline_state(ad, CODE, store)
    elif kind == "lag":
        lag.analyze_lag(ad, CODE, DRIVER, store=store)
    elif kind == "forecast":
        qra.forecast(ad, CODE, 72, store=store)
    else:
        behaviour.assess(ad, store=store)


SUBJECTS = {"baseline": CODE, "lag": f"{CODE}|{DRIVER}", "forecast": CODE,
            "behaviour_reference": "asset", "departure_reference": "asset"}


@pytest.mark.parametrize("kind", ms.KINDS)
def test_malformed_payload_is_a_miss_and_refit(kind, full_store, dam):
    subject = SUBJECTS[kind]
    good = full_store.raw(kind, subject)
    modes = CORRUPTIONS if kind in ("baseline", "lag") else \
        ("drop_array", "bad_shape", "drop_state_key", "none_array")
    for mode in modes:
        st = GarbageStore(full_store, kind, subject, _corrupt(good, kind, mode))
        _run(kind, dam[1], st)                        # must not raise
        assert st.count("put", kind) == 1, (kind, mode)
        assert st.count("put") == 1, (kind, mode)     # only the corrupted kind is refitted
        assert _payload_equal((st.raw(kind, subject)[0]["state"], st.raw(kind, subject)[1]),
                              (good[0]["state"], good[1])), (kind, mode)


@pytest.mark.parametrize("kind", ["baseline", "lag", "forecast", "behaviour_reference",
                                  "departure_reference"])
def test_valid_stored_states_pass_validation(kind, full_store):
    mod = {"baseline": baseline_mod, "lag": lag, "forecast": qra,
           "behaviour_reference": behaviour}.get(kind)
    if mod is None:
        from sensorsense.analytics import explain as mod
    meta, arrays = full_store.raw(kind, SUBJECTS[kind])
    mod.validate_state(mod.state_from_payload(meta["state"], arrays))
