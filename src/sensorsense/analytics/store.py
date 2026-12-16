"""Model-store protocol and helpers (analytics side; skill model-store).

Fitted model *states* are separated from applying them. Each kind has a ``SCHEMA_VERSION``,
``state_to_payload(state) -> (meta, arrays)`` and ``state_from_payload(meta, arrays)``:

    kind                  subject                    module
    baseline              sensor code ("PZ-03")      baseline.py      (HST fit + CV residuals)
    behaviour_reference   "asset" (14-day windows),  behaviour.py     (frozen + rolling MSPC,
                          "asset@w<N>" otherwise                       feature scaling, PCA,
                                                                       UMAP-lite, GMM, novelty)
    departure_reference   same as behaviour          explain.py       (first-year out-of-sample
                                                                       scores, threshold, rolling
                                                                       per-instrument reference)
    lag                   "SENSOR|driver"            lag.py           (per-method estimates,
                                                                       bootstrap resamples, the
                                                                       LightGBM booster as text)
    forecast              sensor code                qra.py           (LightGBM member as text,
                                                                       QRA weights per quantile,
                                                                       conformal scores, ACI state)

Code dependencies per kind: ``KIND_MODULES``. Refit cadence analytics enforces itself:
``REFIT_AFTER_NEW_DAYS`` / ``refit_due`` (forecast: 7 days of new data).

Derived replays (``alerts.daily_status``) are results, not models: they go through an optional
``ResultsCacheProtocol`` (``get(key)`` / ``put(key, value)``, JSON-safe values), see
``cached_json``.

``meta`` is JSON-safe (str / int / float / bool / None / lists / dicts; no NaN) and ``arrays``
are numeric numpy arrays (float64 / int64 / bool; never object), so the storage can use
``meta.json`` + ``arrays.npz`` loaded with ``allow_pickle=False``. Nothing here does file or
database I/O: the store is injected.

Protocol (``ModelStoreProtocol``)::

    get(kind, subject, fingerprint_inputs) -> (meta, arrays) | None
    put(kind, subject, payload=(meta, arrays), train_window, metrics) -> None

``fingerprint_inputs`` = {"schema_version": int, "inputs": [codes the model reads],
"sensor_set": hex, "hyper": {...}, "key": hex}. ``key`` is sha256 over all of the others: a
stored artifact whose ``meta["fingerprint_key"]`` differs must not be reused.
``train_window`` = {"start": iso | None, "end": iso day label (the whole day counts),
"inputs": [codes], "n_samples": int, "data_fingerprint": hex}. ``data_fingerprint`` hashes the
readings of ``inputs`` with timestamps in [start, end-day + 1 day). Readings appended after the
window do not change it, so they do not invalidate a model.

Whatever the store does, ``load_or_fit`` re-checks a returned payload before using it (kind,
subject, schema version, fingerprint key, training-window data fingerprint against the current
accessor). Any mismatch or an unreadable payload counts as a miss: the state is fitted and
``put`` again.
"""

from __future__ import annotations

import copy
import hashlib
import io
import json
import threading
from collections.abc import Callable, Iterable
from typing import Any, Protocol, runtime_checkable

import numpy as np
import pandas as pd

from .accessor import AssetData

Payload = tuple[dict, dict[str, np.ndarray]]

KINDS = ("baseline", "behaviour_reference", "departure_reference", "lag", "forecast")

# Analytics source files (in ``sensorsense/analytics/``) each kind's fit depends on: the
# transitive closure of the intra-analytics imports (function-local ones included) of the
# kind's fit module (``KIND_ROOTS``). The backend hashes only these files + SCHEMA_VERSION for
# the code fingerprint, so editing e.g. explain.py does not invalidate baselines.
# tests/ml/test_model_store_round2.py checks the lists against the actual imports.
KIND_ROOTS = {"baseline": "baseline", "behaviour_reference": "behaviour",
              "departure_reference": "explain", "lag": "lag", "forecast": "qra"}
_BEHAVIOUR_MODULES = ["_json.py", "accessor.py", "adaptive.py", "alerts.py", "baseline.py",
                      "behaviour.py", "changepoint.py", "explain.py", "faults.py", "health.py",
                      "quality.py", "rca.py", "store.py", "tarp.py", "tof.py", "umap_lite.py"]
KIND_MODULES: dict[str, list[str]] = {
    "baseline": ["accessor.py", "baseline.py", "store.py"],
    "behaviour_reference": list(_BEHAVIOUR_MODULES),
    "departure_reference": list(_BEHAVIOUR_MODULES),
    "lag": ["accessor.py", "lag.py", "store.py"],
    "forecast": ["_json.py", "accessor.py", "adaptive.py", "baseline.py", "conformal.py",
                 "health.py", "qra.py", "quality.py", "store.py"],
}

# Data-time refit cadence analytics enforces itself (days of new data after the training
# window's end day); other kinds follow the backend's cadence.
REFIT_AFTER_NEW_DAYS = {"forecast": 7}


def kind_modules(kind: str) -> list[str]:
    """Analytics file names the fit of ``kind`` depends on (see ``KIND_MODULES``)."""
    if kind not in KIND_MODULES:
        raise ValueError(f"unknown model kind {kind!r}")
    return list(KIND_MODULES[kind])
ASSET_SUBJECT = "asset"
ALLOWED_DTYPES = ("f", "i", "u", "b")         # numpy dtype kinds allowed in ``arrays``


@runtime_checkable
class ModelStoreProtocol(Protocol):
    def get(self, kind: str, subject: str, fingerprint_inputs: dict) -> Payload | None: ...

    def put(self, kind: str, subject: str, payload: Payload, train_window: dict,
            metrics: dict[str, float]) -> None: ...


# =========================================================================== subjects
def asset_subject(window_days: int = 14) -> str:
    """Subject of the asset-level kinds (they depend on the feature window length)."""
    return ASSET_SUBJECT if int(window_days) == 14 else f"{ASSET_SUBJECT}@w{int(window_days)}"


def subjects(ad: AssetData, kind: str, window_days: int = 14) -> list[str]:
    """Subjects of ``kind`` on the asset (baseline: every response instrument)."""
    if kind == "baseline":
        return ad.list_codes(include_drivers=False)
    if kind in ("behaviour_reference", "departure_reference"):
        return [asset_subject(window_days)]
    raise ValueError(f"unknown model kind {kind!r}")


def default_inputs(ad: AssetData, kind: str, subject: str) -> list[str]:
    """Instruments whose readings a model reads: the sensor and the asset's driver instruments
    for ``baseline``; every instrument for the asset-level kinds."""
    if kind == "baseline":
        return sorted({subject, *ad.driver_sensors.values()})
    return sorted(ad.sensors)


# =========================================================================== fingerprints
def _sha(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"),
                                     default=str).encode()).hexdigest()[:32]


def sensor_signature(ad: AssetData, codes: Iterable[str]) -> list[list]:
    """Everything about the instruments a model depends on (configuration, not readings):
    kind, role, declared drivers, zone, position, alert level and limits (behaviour uses
    zones / positions for coupling and alert levels for the reference guard)."""
    out = []
    for c in sorted(set(codes)):
        if not ad.has(c):
            out.append([c, "missing"])
            continue
        s = ad.spec(c)
        out.append([c, s.kind, s.role, sorted(s.drivers), s.zone,
                    [round(float(v), 3) for v in s.position],
                    None if s.alert_level is None else float(s.alert_level),
                    None if s.limits is None else [float(v) for v in s.limits]])
    return out


def sensor_set(ad: AssetData, codes: Iterable[str]) -> str:
    return _sha(sensor_signature(ad, codes))


def fingerprint_inputs(ad: AssetData, kind: str, subject: str, schema_version: int,
                       hyper: dict | None = None,
                       inputs: Iterable[str] | None = None) -> dict:
    """What a stored model of (kind, subject) must match to be reused (except the readings
    inside its training window, which ``load_or_fit`` checks from ``meta["train_window"]``)."""
    inputs = sorted(set(inputs)) if inputs is not None else default_inputs(ad, kind, subject)
    out = {"kind": kind, "subject": subject, "schema_version": int(schema_version),
           "inputs": inputs, "sensor_set": sensor_set(ad, inputs),
           "drivers": dict(sorted(ad.driver_sensors.items())), "hyper": dict(hyper or {})}
    out["key"] = _sha(out)
    return out


DAY_NS = 86_400 * 10**9


def _ns(t) -> int | None:
    if t is None:
        return None
    ts = pd.Timestamp(t)
    if ts.tzinfo is not None:
        ts = ts.tz_convert("UTC").tz_localize(None)
    return int(ts.value)


def window_bounds(start, end) -> tuple[int | None, int | None]:
    """[lo, hi) in ns. A midnight ``end`` is a day label: the whole day counts."""
    lo, hi = _ns(start), _ns(end)
    if hi is not None:
        hi = hi + DAY_NS if hi % DAY_NS == 0 else hi + 1
    return lo, hi


def data_fingerprint(ad: AssetData, codes: Iterable[str], start=None, end=None) -> str:
    """sha256 of the readings (int64 ns timestamps + float64 values) of ``codes`` inside the
    training window (same algorithm as ``modelstore.fingerprints.data_fingerprint``)."""
    codes = sorted(set(codes))
    lo, hi = window_bounds(start, end)

    def build() -> str:
        h = hashlib.sha256()
        for p in ("data-v1", lo, hi):
            h.update(str(p).encode() + b"\0")
        for c in codes:
            h.update(c.encode() + b"\0")
            if not ad.has(c):
                continue
            df = ad.get_series(c)
            if df.empty:
                continue
            ts = df["timestamp"].to_numpy().astype("datetime64[ns]").astype(np.int64)
            a = 0 if lo is None else int(np.searchsorted(ts, lo, "left"))
            b = len(ts) if hi is None else int(np.searchsorted(ts, hi, "left"))
            h.update(np.ascontiguousarray(ts[a:b]).tobytes())
            h.update(np.ascontiguousarray(df["value"].to_numpy(dtype=float)[a:b]).tobytes())
        return h.hexdigest()[:32]

    return ad.memo(("store.data_fp", tuple(codes), lo, hi), build)


def make_train_window(ad: AssetData, inputs: Iterable[str], start, end,
                      n_samples: int) -> dict:
    """``train_window`` for ``put``: ``end`` is the last day label the fit read."""
    inputs = sorted(set(inputs))
    start = None if start is None else pd.Timestamp(start)
    end = pd.Timestamp(end).normalize()
    return {"start": None if start is None else start.isoformat(), "end": end.isoformat(),
            "inputs": inputs, "n_samples": int(n_samples),
            "data_fingerprint": data_fingerprint(ad, inputs, start, end)}


def first_reading(ad: AssetData, codes: Iterable[str]) -> pd.Timestamp | None:
    starts = [ad.get_series(c)["timestamp"].iloc[0] for c in codes
              if ad.has(c) and ad.has_data(c)]
    return min(starts) if starts else None


def refit_due(kind: str, train_window: dict | None, data_end) -> bool:
    """True when ``kind`` has a data-time cadence (``REFIT_AFTER_NEW_DAYS``) and ``data_end``
    (latest reading) is at least that many days after the training window's end day."""
    days = REFIT_AFTER_NEW_DAYS.get(kind)
    if days is None or not train_window or train_window.get("end") is None or data_end is None:
        return False
    end = pd.Timestamp(train_window["end"])
    latest = pd.Timestamp(data_end)
    if end.tzinfo is not None:
        end = end.tz_convert("UTC").tz_localize(None)
    if latest.tzinfo is not None:
        latest = latest.tz_convert("UTC").tz_localize(None)
    return latest - end.normalize() >= pd.Timedelta(days=days)


def with_refit_rule(kind: str, train_window: dict) -> dict:
    """``train_window`` plus ``refit_after_days`` / ``refit_due_at`` (data time) for kinds with
    an analytics-side cadence, so the backend can schedule the refit."""
    days = REFIT_AFTER_NEW_DAYS.get(kind)
    if days is None:
        return train_window
    due = pd.Timestamp(train_window["end"]).normalize() + pd.Timedelta(days=days)
    return {**train_window, "refit_after_days": int(days), "refit_due_at": due.isoformat()}


# =========================================================================== results cache
@runtime_checkable
class ResultsCacheProtocol(Protocol):
    """Persisted results cache (backend): JSON-safe values by string key."""

    def get(self, key: str) -> Any: ...

    def put(self, key: str, value: Any) -> None: ...


def attach_results_cache(ad: AssetData, cache: ResultsCacheProtocol | None) -> None:
    """Attach ``cache`` to the accessor (when it has none) so every derived replay on this
    data version uses it."""
    if cache is not None and getattr(ad, "results_cache", None) is None:
        ad.results_cache = cache


def cached_json(ad: AssetData, key: str, build: Callable[[], Any]) -> Any:
    """``build()`` through ``ad.results_cache`` when attached: a JSON-safe value is read with
    ``get(key)``, else built and ``put``. Errors of the cache count as a miss."""
    cache = getattr(ad, "results_cache", None)
    if cache is None:
        return build()
    try:
        got = cache.get(key)
    except Exception:  # noqa: BLE001 - a broken cache must never break an analysis
        got = None
    if got is not None:
        return got
    value = build()
    try:
        cache.put(key, value)
    except Exception:  # noqa: BLE001
        pass
    return value


# =========================================================================== text <-> arrays
def text_to_array(text: str) -> np.ndarray:
    """UTF-8 text (e.g. ``booster.model_to_string()``) as a uint8 array for ``arrays.npz``."""
    return np.frombuffer(text.encode("utf-8"), dtype=np.uint8).copy()


def array_to_text(arr: np.ndarray) -> str:
    return np.asarray(arr, dtype=np.uint8).tobytes().decode("utf-8")


def booster_from_array(arr: np.ndarray):
    import lightgbm as lgb

    return lgb.Booster(model_str=array_to_text(arr))


def last_reading(ad: AssetData, codes: Iterable[str]) -> pd.Timestamp | None:
    ends = [ad.get_series(c)["timestamp"].iloc[-1] for c in codes
            if ad.has(c) and ad.has_data(c)]
    return max(ends) if ends else None


# =========================================================================== payload helpers
def check_arrays(arrays: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    """Arrays must be numeric (no object / string arrays: they would need pickle)."""
    out = {}
    for k, v in arrays.items():
        a = np.asarray(v)
        if a.dtype.kind not in ALLOWED_DTYPES:
            raise TypeError(f"array {k!r} has dtype {a.dtype}; only numeric/bool allowed")
        out[str(k)] = a
    return out


def json_safe(obj: Any) -> Any:
    """Meta -> plain JSON types; NaN / inf are not allowed (they belong in ``arrays``)."""
    if isinstance(obj, dict):
        return {str(k): json_safe(v) for k, v in obj.items()}
    if isinstance(obj, list | tuple):
        return [json_safe(v) for v in obj]
    if isinstance(obj, np.bool_ | bool):
        return bool(obj)
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, float | np.floating):
        f = float(obj)
        if not np.isfinite(f):
            raise ValueError("non-finite float in meta; store it in arrays")
        return f
    if isinstance(obj, pd.Timestamp):
        return obj.isoformat()
    if obj is None or isinstance(obj, str | int):
        return obj
    raise TypeError(f"meta value of type {type(obj).__name__} is not JSON-safe")


def wrap(kind: str, subject: str, inputs: dict, body: dict, arrays: dict[str, np.ndarray],
         train_window: dict | None = None, metrics: dict | None = None) -> Payload:
    """Full payload: header (kind, subject, schema, fingerprint key, window, metrics, array
    manifest) + the kind's own ``state`` meta."""
    arrays = check_arrays(arrays)
    meta = {"kind": kind, "subject": subject, "schema_version": inputs["schema_version"],
            "fingerprint_key": inputs["key"], "hyper": inputs["hyper"],
            "inputs": inputs["inputs"], "train_window": train_window,
            "metrics": metrics or {},
            "arrays": {k: [str(a.dtype), list(a.shape)] for k, a in arrays.items()},
            "state": body}
    return json_safe(meta), arrays


def check_payload(ad: AssetData, payload: Payload, inputs: dict) -> str | None:
    """Why a stored payload may not be reused (None = valid)."""
    try:
        meta, arrays = payload
        if not (isinstance(meta, dict) and isinstance(arrays, dict)
                and isinstance(meta.get("state"), dict)):
            return "malformed"
        for a in arrays.values():
            if not isinstance(a, np.ndarray) or a.dtype.kind not in ALLOWED_DTYPES:
                return "malformed"
        if meta.get("kind") != inputs["kind"] or meta.get("subject") != inputs["subject"]:
            return "kind_or_subject_mismatch"
        if int(meta.get("schema_version", -1)) != int(inputs["schema_version"]):
            return "schema_changed"
        if meta.get("fingerprint_key") != inputs["key"]:
            return "inputs_changed"
        tw = meta.get("train_window") or {}
        if data_fingerprint(ad, tw.get("inputs", ()), tw.get("start"), tw.get("end")) \
                != tw.get("data_fingerprint"):
            return "training_data_changed"
        for k, (dtype, shape) in (meta.get("arrays") or {}).items():
            if k not in arrays or list(np.shape(arrays[k])) != list(shape) \
                    or str(np.asarray(arrays[k]).dtype) != dtype:
                return "arrays_mismatch"
    except Exception:  # noqa: BLE001 - whatever the payload is, it is not reusable
        return "unreadable"
    return None


# =========================================================================== state validation
class InvalidState(ValueError):
    """A stored state that is incomplete or inconsistent: treated as a miss (refit + put)."""


def need(cond: bool, what: str) -> None:
    if not cond:
        raise InvalidState(what)


def need_array(a: Any, name: str, ndim: int | None = None, kind: str = "f",
               shape: tuple | None = None, finite: bool = False,
               min_size: int = 0) -> np.ndarray:
    """``a`` is a numpy array of dtype kind in ``kind`` (e.g. "f", "iu", "b"), with ``ndim``
    dimensions, ``shape`` (None = any length on that axis), at least ``min_size`` elements and,
    when ``finite``, no NaN / inf."""
    need(isinstance(a, np.ndarray), f"{name}: not an array")
    need(a.dtype.kind in kind, f"{name}: dtype {a.dtype}")
    need(ndim is None or a.ndim == ndim, f"{name}: ndim {a.ndim}")
    if shape is not None:
        need(len(shape) == a.ndim and all(s is None or int(s) == d
                                          for s, d in zip(shape, a.shape, strict=True)),
             f"{name}: shape {a.shape} != {shape}")
    need(a.size >= min_size, f"{name}: size {a.size}")
    if finite and a.dtype.kind == "f":
        need(bool(np.isfinite(a).all()), f"{name}: non-finite values")
    return a


def need_float(v: Any, name: str, finite: bool = True) -> float:
    need(isinstance(v, int | float | np.integer | np.floating) and not isinstance(v, bool),
         f"{name}: not a number")
    need(not finite or bool(np.isfinite(float(v))), f"{name}: not finite")
    return float(v)


def need_codes(v: Any, name: str) -> list[str]:
    need(isinstance(v, list) and all(isinstance(c, str) for c in v), f"{name}: not a str list")
    return v


def load_or_fit(store: ModelStoreProtocol | None, ad: AssetData, kind: str, subject: str,
                inputs: dict, fit: Callable[[], Any],
                to_payload: Callable[[Any], tuple[dict, dict[str, np.ndarray]]],
                from_payload: Callable[[dict, dict[str, np.ndarray]], Any],
                window: Callable[[Any], dict], metrics: Callable[[Any], dict],
                validate: Callable[[Any], Any] | None = None) -> tuple[Any, bool]:
    """(state, loaded_from_store). With ``store=None`` this is ``fit()``. A stored state that
    fails ``from_payload`` or ``validate`` is a miss: it is refitted and put."""
    if store is None:
        return fit(), False
    state = load(store, ad, kind, subject, inputs, from_payload, validate)
    if state is not None:
        return state, True
    state = fit()
    body, arrays = to_payload(state)
    save(store, kind, subject, inputs, body, arrays, window(state), metrics(state))
    return state, False


def load(store: ModelStoreProtocol | None, ad: AssetData, kind: str, subject: str,
         inputs: dict, from_payload: Callable[[dict, dict[str, np.ndarray]], Any],
         validate: Callable[[Any], Any] | None = None) -> Any:
    """The stored state if the store has a valid one (``check_payload``, then ``from_payload``
    and ``validate(state)`` without an exception), else None (a miss: the caller refits)."""
    got = load_payload(store, ad, kind, subject, inputs)
    if got is None:
        return None
    try:
        state = from_payload(got[0]["state"], got[1])
        if validate is not None:
            validate(state)
        return state
    except Exception:  # noqa: BLE001 - malformed / incomplete state -> refit, never crash
        return None


def load_payload(store: ModelStoreProtocol | None, ad: AssetData, kind: str, subject: str,
                 inputs: dict) -> Payload | None:
    """The stored (meta, arrays) when the store has a payload that passes ``check_payload``."""
    if store is None:
        return None
    got = store.get(kind, subject, inputs)
    if got is None or check_payload(ad, got, inputs) is not None:
        return None
    return got


def save(store: ModelStoreProtocol, kind: str, subject: str, inputs: dict, body: dict,
         arrays: dict[str, np.ndarray], train_window: dict, metrics: dict | None) -> None:
    m = {k: float(v) for k, v in (metrics or {}).items()
         if v is not None and np.isfinite(float(v))}
    store.put(kind, subject, wrap(kind, subject, inputs, body, arrays, train_window, m),
              train_window, m)


def resolve(ad: AssetData, store: ModelStoreProtocol | None) -> ModelStoreProtocol | None:
    """Explicit ``store`` argument, else the one attached to the accessor (``ad.model_store``)."""
    return store if store is not None else getattr(ad, "model_store", None)


# =========================================================================== test store
class InMemoryModelStore:
    """Reference implementation for tests: one artifact per (kind, subject), payloads go
    through real serialisation (``json`` + ``np.savez`` / ``np.load(allow_pickle=False)``), so
    the round trip is the one a file store does. Counts gets / hits / misses / puts."""

    def __init__(self):
        self._items: dict[tuple[str, str], tuple[bytes, bytes, dict, dict]] = {}
        self._lock = threading.Lock()
        self.calls: list[tuple[str, str, str]] = []        # (op, kind, subject)

    # protocol ----------------------------------------------------------------------
    def get(self, kind: str, subject: str, fingerprint_inputs: dict) -> Payload | None:
        with self._lock:
            item = self._items.get((kind, subject))
        if item is None:
            self.calls.append(("miss", kind, subject))
            return None
        meta_b, arr_b, _, _ = item
        meta = json.loads(meta_b)
        if meta.get("fingerprint_key") != fingerprint_inputs.get("key"):
            self.calls.append(("miss", kind, subject))
            return None
        with np.load(io.BytesIO(arr_b), allow_pickle=False) as z:
            arrays = {k: z[k] for k in z.files}
        self.calls.append(("hit", kind, subject))
        return meta, arrays

    def put(self, kind: str, subject: str, payload: Payload, train_window: dict,
            metrics: dict[str, float]) -> None:
        meta, arrays = payload
        meta_b = json.dumps(meta, allow_nan=False).encode()
        buf = io.BytesIO()
        np.savez(buf, **check_arrays(arrays))
        with self._lock:
            self._items[(kind, subject)] = (meta_b, buf.getvalue(), copy.deepcopy(train_window),
                                            dict(metrics))
        self.calls.append(("put", kind, subject))

    # test helpers --------------------------------------------------------------------
    def count(self, op: str, kind: str | None = None) -> int:
        return sum(1 for o, k, _ in self.calls if o == op and (kind is None or k == kind))

    def keys(self) -> list[tuple[str, str]]:
        return sorted(self._items)

    def raw(self, kind: str, subject: str) -> Payload:
        meta_b, arr_b, _, _ = self._items[(kind, subject)]
        with np.load(io.BytesIO(arr_b), allow_pickle=False) as z:
            return json.loads(meta_b), {k: z[k] for k in z.files}

    def replace(self, kind: str, subject: str, payload: Payload) -> None:
        """Overwrite an artifact (tests: tampering, schema changes)."""
        meta, arrays = payload
        buf = io.BytesIO()
        np.savez(buf, **arrays)
        with self._lock:
            _, _, tw, m = self._items[(kind, subject)]
            self._items[(kind, subject)] = (json.dumps(meta).encode(), buf.getvalue(), tw, m)

    def reset_calls(self) -> None:
        self.calls.clear()
