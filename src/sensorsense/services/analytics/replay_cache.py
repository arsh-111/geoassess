"""``results_cache`` for the analytics' derived replays (e.g. ``alerts.daily_status``).

Replays are results, not models (skill model-store, round 2): they are kept in the persisted
results cache (``assets.load_cached_result`` / ``save_cached_result``), whose rows are keyed by
the asset's data version, the analytics code fingerprint and the active-models token (hash of
the active model ids). New readings or a refit therefore make them misses.

One ``ReplayCache`` per ``AssetData`` (memoised on it), handed to ``behaviour.assess`` and
``alerts.alert_history`` as ``results_cache=`` when their signature accepts it. Interface (any
of these forms)::

    cache.get(key, default=None) -> value | default
    cache.put(key, value)          # also: cache.set / cache[key] = value
    cache.get_or_compute(key, fn)  # also: cache(key, fn)

``key`` is a string or a tuple of plain values. Values are pandas DataFrames / Series, numpy
arrays, dicts, lists, tuples, timestamps and JSON scalars; they round-trip exactly (floats keep
every bit, NaN/inf included, dtypes and indexes are restored). A value that cannot be encoded is
kept in memory only.

Writes are deferred: ``put`` keeps the value in memory and ``flush`` (called by the analytics
service after the entry point returns) persists it under the *final* active-models token, so a
replay computed during a cold start (while models are still being stored) is not saved under
an intermediate token that would never match again.
"""

from __future__ import annotations

import hashlib
import logging
import threading
from datetime import datetime

import numpy as np
import pandas as pd

log = logging.getLogger("sensorsense.analytics.replay")

_MISSING = object()
PREFIX = "replay/"


def key_name(key) -> str:
    """Results-cache name of a replay key: ``replay/<sha24>`` (the analytics' keys are long;
    a short name keeps the database key readable and recognisable as a replay)."""
    raw = "/".join(str(k) for k in key) if isinstance(key, tuple | list) else str(key)
    return PREFIX + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


# --------------------------------------------------------------------------- codec
class Unencodable(TypeError):
    pass


def _enc_array(a: np.ndarray) -> dict:
    a = np.asarray(a)
    if a.dtype.kind in "fiub":
        return {"__nd__": a.dtype.str, "shape": list(a.shape), "data": a.ravel().tolist()}
    if a.dtype.kind in "mM":
        return {"__nd__": a.dtype.str, "shape": list(a.shape),
                "data": a.view("i8").ravel().tolist()}
    if a.dtype.kind in "OU":
        flat = a.ravel().tolist()
        if all(v is None or isinstance(v, str | bool | int | float) for v in flat):
            return {"__nd__": "O" if a.dtype.kind == "O" else a.dtype.str,
                    "shape": list(a.shape), "data": flat}
    raise Unencodable(f"array of dtype {a.dtype}")


def _dec_array(d: dict) -> np.ndarray:
    dt = np.dtype(d["__nd__"]) if d["__nd__"] != "O" else np.dtype(object)
    if dt.kind in "mM":
        return np.array(d["data"], dtype="i8").view(dt).reshape(d["shape"])
    return np.array(d["data"], dtype=dt).reshape(d["shape"])


def _enc_index(ix: pd.Index) -> dict:
    if isinstance(ix, pd.MultiIndex):
        raise Unencodable("MultiIndex")
    if isinstance(ix, pd.DatetimeIndex):
        tz = None if ix.tz is None else str(ix.tz)
        vals = (ix.tz_convert("UTC").tz_localize(None) if tz else ix).asi8
        return {"__dti__": vals.tolist(), "tz": tz, "name": ix.name,
                "freq": None if ix.freq is None else ix.freqstr,
                "unit": getattr(ix, "unit", "ns")}
    if isinstance(ix, pd.RangeIndex):
        return {"__range__": [ix.start, ix.stop, ix.step], "name": ix.name}
    return {"__ix__": _enc_array(ix.to_numpy()), "name": ix.name}


def _dec_index(d: dict) -> pd.Index:
    if "__dti__" in d:
        unit = d.get("unit") or "ns"
        ix = pd.DatetimeIndex(np.array(d["__dti__"], dtype="i8").view(f"datetime64[{unit}]"),
                              name=d.get("name"))
        if d.get("tz"):
            ix = ix.tz_localize("UTC").tz_convert(d["tz"])
        if d.get("freq"):
            try:
                ix.freq = d["freq"]
            except (ValueError, TypeError):
                pass
        return ix
    if "__range__" in d:
        return pd.RangeIndex(*d["__range__"], name=d.get("name"))
    return pd.Index(_dec_array(d["__ix__"]), name=d.get("name"))


def _enc_series(s: pd.Series) -> dict:
    if isinstance(s.dtype, pd.CategoricalDtype) or s.dtype.kind not in "fiubmMO":
        raise Unencodable(f"series dtype {s.dtype}")
    if getattr(s.dtype, "tz", None) is not None:
        vals = s.dt.tz_convert("UTC").dt.tz_localize(None).to_numpy()
        return {"values": _enc_array(vals), "tz": str(s.dtype.tz)}
    return {"values": _enc_array(s.to_numpy())}


def _dec_series_values(d: dict, index: pd.Index, name):
    s = pd.Series(_dec_array(d["values"]), index=index, name=name)
    if d.get("tz"):
        s = s.dt.tz_localize("UTC").dt.tz_convert(d["tz"])
    return s


def encode(v):
    if v is None or isinstance(v, bool | str):
        return v
    if isinstance(v, int | float) and not isinstance(v, np.generic):
        return v
    if isinstance(v, np.generic):
        return {"__np__": np.asarray(v).dtype.str, "v": encode(v.item())
                if np.asarray(v).dtype.kind not in "mM" else int(np.asarray(v).view("i8"))}
    if isinstance(v, pd.DataFrame):
        if not all(isinstance(c, str | int) for c in v.columns):
            raise Unencodable("DataFrame columns must be str/int")
        return {"__df__": {"index": _enc_index(v.index),
                           "columns": [_enc_index(v.columns)],
                           "data": [_enc_series(v.iloc[:, i]) for i in range(v.shape[1])]}}
    if isinstance(v, pd.Series):
        return {"__series__": {"index": _enc_index(v.index), "name": v.name,
                               "data": _enc_series(v)}}
    if isinstance(v, pd.Index):
        return {"__index__": _enc_index(v)}
    if isinstance(v, np.ndarray):
        return _enc_array(v)
    if isinstance(v, pd.Timestamp):
        return {"__ts__": v.isoformat()}
    if isinstance(v, datetime):
        return {"__dt__": v.isoformat()}
    if isinstance(v, pd.Timedelta):
        return {"__td__": int(v.value)}
    if isinstance(v, tuple):
        return {"__tuple__": [encode(x) for x in v]}
    if isinstance(v, list):
        return [encode(x) for x in v]
    if isinstance(v, set | frozenset):
        return {"__set__": [encode(x) for x in sorted(v, key=repr)]}
    if isinstance(v, dict):
        if all(isinstance(k, str) for k in v) and not any(k.startswith("__") for k in v):
            return {k: encode(x) for k, x in v.items()}
        return {"__dict__": [[encode(k), encode(x)] for k, x in v.items()]}
    raise Unencodable(type(v).__name__)


def decode(v):
    if isinstance(v, list):
        return [decode(x) for x in v]
    if not isinstance(v, dict):
        return v
    if "__nd__" in v:
        return _dec_array(v)
    if "__np__" in v:
        dt = np.dtype(v["__np__"])
        if dt.kind in "mM":
            return np.array(v["v"], dtype="i8").view(dt)[()]
        return dt.type(decode(v["v"]))
    if "__df__" in v:
        d = v["__df__"]
        index = _dec_index(d["index"])
        cols = _dec_index(d["columns"][0])
        frame = pd.DataFrame({i: _dec_series_values(s, index, None)
                              for i, s in enumerate(d["data"])}, index=index)
        frame.columns = cols
        return frame
    if "__series__" in v:
        d = v["__series__"]
        return _dec_series_values(d["data"], _dec_index(d["index"]), d.get("name"))
    if "__index__" in v:
        return _dec_index(v["__index__"])
    if "__ts__" in v:
        return pd.Timestamp(v["__ts__"])
    if "__dt__" in v:
        return datetime.fromisoformat(v["__dt__"])
    if "__td__" in v:
        return pd.Timedelta(int(v["__td__"]))
    if "__tuple__" in v:
        return tuple(decode(x) for x in v["__tuple__"])
    if "__set__" in v:
        return {decode(x) for x in v["__set__"]}
    if "__dict__" in v:
        return {_hashable(decode(k)): decode(x) for k, x in v["__dict__"]}
    return {k: decode(x) for k, x in v.items()}


def _hashable(k):
    return tuple(k) if isinstance(k, list) else k


def _copy(v):
    """Callers may mutate what they get: hand out copies of mutable pandas/numpy values."""
    if isinstance(v, pd.DataFrame | pd.Series | np.ndarray):
        return v.copy()
    return v


# --------------------------------------------------------------------------- the cache
class ReplayCache:
    """Persisted results cache for one asset at one data version (see module docstring)."""

    def __init__(self, asset_id: str, version: int):
        self.asset_id = asset_id
        self.version = version
        self._lock = threading.Lock()
        self._mem: dict[str, object] = {}
        self._pending: dict[str, object] = {}       # name -> encoded value
        self.hits = 0           # served from memory or the database
        self.persisted_hits = 0
        self.misses = 0
        self.writes = 0

    # ------------------------------------------------------------------ protocol
    def get(self, key, default=None):
        name = key_name(key)
        with self._lock:
            if name in self._mem:
                self.hits += 1
                return _copy(self._mem[name])
        from ..assets import service as assets

        raw = assets.load_cached_result(self.asset_id, name, self.version)
        value = _MISSING
        if raw is not None:
            try:
                value = decode(raw)
            except Exception:
                log.exception("cached replay %s of %s is unreadable", name, self.asset_id)
        with self._lock:
            if value is _MISSING:
                self.misses += 1
                return default
            self._mem.setdefault(name, value)
            self.hits += 1
            self.persisted_hits += 1
        return _copy(value)

    def put(self, key, value) -> None:
        name = key_name(key)
        try:
            enc = encode(value)
        except Unencodable as exc:
            log.debug("replay %s of %s kept in memory only: %s", name, self.asset_id, exc)
            enc = _MISSING
        with self._lock:
            self._mem[name] = _copy(value)
            if enc is not _MISSING:
                self._pending[name] = enc

    set = put

    def __getitem__(self, key):
        v = self.get(key, _MISSING)
        if v is _MISSING:
            raise KeyError(key)
        return v

    def __setitem__(self, key, value) -> None:
        self.put(key, value)

    def __contains__(self, key) -> bool:
        return self.get(key, _MISSING) is not _MISSING

    def get_or_compute(self, key, fn):
        v = self.get(key, _MISSING)
        if v is _MISSING:
            v = fn()
            self.put(key, v)
        return v

    __call__ = get_or_compute

    # ------------------------------------------------------------------ persistence
    def flush(self) -> int:
        """Persist the values put since the last flush (under the current models token)."""
        from ..assets import service as assets

        with self._lock:
            batch, self._pending = self._pending, {}
        for name, enc in batch.items():
            assets.save_cached_result(self.asset_id, name, self.version, enc)
        self.writes += len(batch)
        return len(batch)


def for_accessor(ad) -> ReplayCache:
    """The accessor's replay cache (one per AssetData = asset + data version)."""
    return ad.memo(("replay_cache",), lambda: ReplayCache(ad.asset_id, ad.version))
