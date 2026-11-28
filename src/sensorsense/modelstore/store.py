"""``ModelStore``: the model-store implementation handed to the analytics as ``store=``.

One instance is bound to one asset's ``AssetData`` (the asset id, its sensors and readings at
one data version). Analytics call

    store.get(kind, subject, schema_version=..., [data_fingerprint=...]) -> (meta, arrays) | None
    store.put(kind, subject, meta, arrays, schema_version=..., [train_start=, train_end=,
              n_samples=, metrics=, inputs=, data_fingerprint=]) -> artifact id

``get`` reuses the active artifact only when ALL hold (skill model-store, "Validity"):
same schema version and code fingerprint, same sensor set, same readings inside the training
window, files intact (sha256). Otherwise the artifact is marked ``stale`` (or ``failed`` for
bad files) with a reason and ``None`` is returned, so the caller fits and ``put``s a new
version. An artifact past its refit due date is still served (it is valid) and a background
refit is requested through ``on_due``. Readings appended after the window do not invalidate.
"""

from __future__ import annotations

import hashlib
import logging
import os
import threading
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta

import numpy as np
import pandas as pd
from sqlalchemy.exc import IntegrityError

from ..db import session_scope
from ..db.models import ModelArtifactRow
from ..services.common.fingerprint import analytics_fingerprint
from . import files
from . import fingerprints as fp
from . import repository as repo

log = logging.getLogger("sensorsense.modelstore")

KINDS = ("baseline", "behaviour_reference", "departure_reference", "lag", "forecast")
ASSET_KINDS = {"behaviour_reference", "departure_reference"}
# refit cadence (days of wall-clock age or of new data), per kind
REFIT_DAYS = {"baseline": 90, "behaviour_reference": 30, "departure_reference": 30,
              "lag": 30, "forecast": 30}


def refit_days(kind: str) -> float:
    env = os.getenv(f"SENSORSENSE_MODEL_REFIT_DAYS_{kind.upper()}") \
        or os.getenv("SENSORSENSE_MODEL_REFIT_DAYS")
    try:
        return float(env) if env else float(REFIT_DAYS.get(kind, 30))
    except ValueError:
        return float(REFIT_DAYS.get(kind, 30))


def _utc(t) -> datetime | None:
    if t is None:
        return None
    ts = pd.Timestamp(t)
    ts = ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")
    return ts.to_pydatetime()


def _aware(t: datetime | None) -> datetime | None:
    return None if t is None else (t if t.tzinfo else t.replace(tzinfo=UTC))


def _clean_metrics(m) -> dict[str, float]:
    out = {}
    for k, v in dict(m or {}).items():
        try:
            f = float(v)
        except (TypeError, ValueError):
            continue
        if np.isfinite(f):
            out[str(k)] = f
    return out


# --------------------------------------------------------------------------- process metrics
class _Counters:
    def __init__(self):
        self.lock = threading.Lock()
        self.by_asset: dict[str, dict[str, int]] = {}

    def add(self, asset_id: str, what: str) -> None:
        with self.lock:
            c = self.by_asset.setdefault(asset_id, {"hits": 0, "misses": 0, "refits": 0})
            c[what] = c.get(what, 0) + 1

    def get(self, asset_id: str) -> dict[str, int]:
        with self.lock:
            return dict(self.by_asset.get(asset_id, {"hits": 0, "misses": 0, "refits": 0}))

    def reset(self, asset_id: str | None = None) -> None:
        with self.lock:
            if asset_id is None:
                self.by_asset.clear()
            else:
                self.by_asset.pop(asset_id, None)


counters = _Counters()


def hit_ratio(asset_id: str) -> float | None:
    """Share of model loads served from the store in this process (None before any load)."""
    c = counters.get(asset_id)
    n = c["hits"] + c["misses"]
    return None if n == 0 else round(c["hits"] / n, 4)


_put_locks: dict[tuple[str, str, str], threading.Lock] = {}
_put_locks_guard = threading.Lock()


def _put_lock(key: tuple[str, str, str]) -> threading.Lock:
    with _put_locks_guard:
        return _put_locks.setdefault(key, threading.Lock())


# --------------------------------------------------------------------------- the store
class ModelStore:
    """Model store bound to one asset's data accessor (see module docstring)."""

    def __init__(self, ad, *, force_kinds: Iterable[str] = (), reason: str | None = None,
                 on_due: Callable[[str, str], None] | None = None,
                 retrain_code: Callable[[str, str], str | None] | None = None):
        self.ad = ad
        self.asset_id = ad.asset_id
        self.force_kinds = set(force_kinds)
        self.reason = reason
        self.on_due = on_due
        self.retrain_code = retrain_code
        self._pending: dict[tuple[str, str], str] = {}    # (kind, subject) -> refit reason
        self._lock = threading.Lock()
        self._forced: set[tuple[str, str]] = set()        # refitted under force_kinds
        self.loaded: list[str] = []          # artifact ids served by this instance
        self.written: list[str] = []         # artifact ids written by this instance

    def force(self, kinds: Iterable[str], reason: str) -> None:
        """Refit ``kinds``: the next ``get`` of each subject of these kinds is a miss (once)."""
        with self._lock:
            self.force_kinds |= set(kinds)
            self.reason = reason
            self._forced = {k for k in self._forced if k[0] not in set(kinds)}

    # ------------------------------------------------------------------ helpers
    def _inputs(self, kind: str, subject: str, inputs) -> list[str]:
        return sorted(set(inputs)) if inputs else fp.default_inputs(self.ad, kind, subject)

    def _sensor_set(self, kind: str, subject: str, inputs: list[str]) -> str:
        codes = sorted(self.ad.sensors) if (kind in ASSET_KINDS
                                            or subject == fp.ASSET_SUBJECT) else inputs
        return fp.sensor_set(self.ad, codes)

    def _data_fp(self, inputs: list[str], start, end, sensor_set: str) -> str:
        window = fp.data_fingerprint(self.ad, inputs, start, end)
        return hashlib.sha256(f"{window}|{sensor_set}".encode()).hexdigest()[:32]

    def _invalid(self, row: ModelArtifactRow, status: str, reason: str) -> None:
        with session_scope() as session:
            repo.mark(session, row.id, status, reason)
        log.info("model %s %s/%s/%s v%d %s: %s", row.id, self.asset_id, row.kind, row.subject,
                 row.version, status, reason)

    # ------------------------------------------------------------------ protocol
    def get(self, kind: str, subject: str, fingerprint_inputs: dict | None = None, *,
            schema_version=None, data_fingerprint: str | None = None,
            code_fingerprint: str | None = None, inputs: Iterable[str] | None = None,
            **_ignored) -> tuple[dict, dict[str, np.ndarray]] | None:
        """(meta, arrays) of the valid active artifact, else None (fit and ``put``).

        ``fingerprint_inputs`` is the analytics' form (``analytics.store.fingerprint_inputs``:
        schema_version, inputs, sensor_set, key); the keywords are the store's own form."""
        subject = str(subject)
        fi = dict(fingerprint_inputs or {})
        if schema_version is None and fi.get("schema_version") is not None:
            schema_version = fi["schema_version"]
        if inputs is None and fi.get("inputs"):
            inputs = fi["inputs"]
        key = fi.get("key")
        if kind in self.force_kinds and (kind, subject) not in self._forced:
            self._pending[(kind, subject)] = self.reason or "manual"
            counters.add(self.asset_id, "refits")
            return None
        with session_scope() as session:
            row = repo.active(session, self.asset_id, kind, subject)
            if row is None and self.retrain_code is not None:
                # marked stale for a queued retrain: still the model to serve until the
                # job writes its successor (requests do not refit it themselves)
                code = self.retrain_code(self.asset_id, kind)
                if code is not None:
                    row = repo.pending_retrain(session, self.asset_id, kind, subject, code)
        if row is None:
            self._pending.setdefault((kind, subject), "first_fit")   # keep an earlier cause
            counters.add(self.asset_id, "misses")
            return None
        reason = self._check(row, schema_version, code_fingerprint, inputs)
        if reason is not None:
            self._invalid(row, "stale", reason)
            self._pending[(kind, subject)] = reason
            counters.add(self.asset_id, "misses")
            return None
        try:
            meta, arrays = files.read(row.path or "", row.sha256)
        except files.Corrupt as exc:
            self._invalid(row, "failed", str(exc))
            self._pending[(kind, subject)] = str(exc)
            counters.add(self.asset_id, "misses")
            return None
        stored_key = (meta.get("payload") or {}).get("fingerprint_key")
        if key is not None and stored_key is not None and stored_key != key:
            self._invalid(row, "stale", "inputs_changed")    # hyper-parameters / drivers
            self._pending[(kind, subject)] = "inputs_changed"
            counters.add(self.asset_id, "misses")
            return None
        caller_fp = meta.get("caller_data_fingerprint")
        if data_fingerprint is not None and caller_fp is not None \
                and str(data_fingerprint) != caller_fp:
            self._invalid(row, "stale", "training_data_changed")
            self._pending[(kind, subject)] = "training_data_changed"
            counters.add(self.asset_id, "misses")
            return None
        counters.add(self.asset_id, "hits")
        with self._lock:
            self.loaded.append(row.id)
        if self._due(row) and self.on_due is not None:
            try:
                self.on_due(self.asset_id, kind)
            except Exception:  # scheduling a refit must never break a request
                log.exception("could not queue the due refit of %s/%s", self.asset_id, kind)
        payload = _restore(dict(meta.get("payload") or {}))
        payload.setdefault("_artifact", {"id": row.id, "version": row.version})
        return payload, arrays

    def _check(self, row: ModelArtifactRow, schema_version, code_fingerprint,
               inputs) -> str | None:
        if schema_version is not None and str(schema_version) != row.schema_version:
            return "schema_changed"
        if (code_fingerprint or analytics_fingerprint()) != row.code_fingerprint:
            return "code_changed"
        ins = self._inputs(row.kind, row.subject, inputs or row.inputs)
        sset = self._sensor_set(row.kind, row.subject, ins)
        if sset != row.sensor_set:
            return "sensor_set_changed"
        if self._data_fp(ins, row.train_start, row.train_end, sset) != row.data_fingerprint:
            return "training_data_changed"
        return None

    def _due(self, row: ModelArtifactRow) -> bool:
        return is_due(row, self.ad.data_range()[1])

    def put(self, kind: str, subject: str, meta, arrays=None, metrics_=None, *,
            schema_version=None, data_fingerprint: str | None = None,
            code_fingerprint: str | None = None, train_start=None, train_end=None,
            n_samples: int | None = None, metrics: dict | None = None,
            inputs: Iterable[str] | None = None, reason: str | None = None,
            refit_after_days: float | None = None, **_ignored) -> str:
        """Persist a fitted state as the new active version; returns its artifact id.

        Two call forms: the analytics' ``put(kind, subject, (meta, arrays), train_window,
        metrics)`` (train_window = {start, end, inputs, n_samples, data_fingerprint}) and the
        store's own ``put(kind, subject, meta, arrays, **keywords)``."""
        if kind not in KINDS:
            raise ValueError(f"unknown model kind {kind!r}")
        if isinstance(meta, tuple):                       # analytics protocol form
            tw = dict(arrays or {})
            meta, arrays = meta
            metrics = metrics if metrics is not None else metrics_
            train_start = train_start if train_start is not None else tw.get("start")
            train_end = train_end if train_end is not None else tw.get("end")
            inputs = inputs or tw.get("inputs")
            n_samples = n_samples if n_samples is not None else tw.get("n_samples")
            data_fingerprint = data_fingerprint or tw.get("data_fingerprint")
        arrays = dict(arrays or {})
        subject = str(subject)
        meta = dict(meta or {})
        schema = str(schema_version if schema_version is not None
                     else meta.get("schema_version", "1"))
        train_start = train_start if train_start is not None else meta.get("train_start")
        train_end = train_end if train_end is not None else meta.get("train_end")
        if train_start is None and train_end is None:          # whole record at fit time
            train_start, train_end = self.ad.data_range()
        if n_samples is None and meta.get("n_samples") is not None:
            n_samples = int(meta["n_samples"])
        metrics = _clean_metrics(metrics if metrics is not None else meta.get("metrics"))
        ins = self._inputs(kind, subject, inputs or meta.get("inputs"))
        sset = self._sensor_set(kind, subject, ins)
        dfp = self._data_fp(ins, train_start, train_end, sset)
        code = code_fingerprint or analytics_fingerprint()
        why = artifact_reason(reason or self._pending.pop((kind, subject), None)
                              or self.reason or "first_fit")
        now = datetime.now(UTC)
        cadence = float(refit_after_days) if refit_after_days else refit_days(kind)
        data_end = _utc(self.ad.data_range()[1])
        doc = {"asset_id": self.asset_id, "kind": kind, "subject": subject,
               "schema_version": schema, "code_fingerprint": code, "data_fingerprint": dfp,
               "caller_data_fingerprint": None if data_fingerprint is None
               else str(data_fingerprint),
               "sensor_set": sset, "inputs": ins,
               "training_window": [_iso(train_start), _iso(train_end)],
               "trained_at": now.isoformat(), "n_samples": n_samples, "metrics": metrics,
               "reason": why, "arrays": files.manifest(arrays), "payload": _jsonable(meta)}
        key = (self.asset_id, kind, subject)
        with _put_lock(key):
            for attempt in range(3):
                with session_scope() as session:
                    version = repo.next_version(session, *key)
                doc["version"] = version
                written = files.write(self.asset_id, kind, subject, version, doc, arrays)
                aid = "ma-" + hashlib.sha256(
                    f"{self.asset_id}/{kind}/{subject}/v{version}/{written.sha256}".encode()
                ).hexdigest()[:12]
                try:
                    with session_scope() as session:
                        repo.supersede_active(session, *key)
                        session.add(ModelArtifactRow(
                            id=aid, asset_id=self.asset_id, kind=kind, subject=subject,
                            version=version, status="active", trained_at=now,
                            train_start=_utc(train_start), train_end=_utc(train_end),
                            n_samples=None if n_samples is None else int(n_samples),
                            schema_version=schema, code_fingerprint=code,
                            data_fingerprint=dfp, sensor_set=sset,
                            size_bytes=written.size_bytes, sha256=written.sha256,
                            path=written.rel_path, metrics=metrics, inputs=ins, reason=why,
                            data_end=data_end,
                            refit_due_at=now + timedelta(days=cadence)))
                        session.flush()
                        pruned = repo.prune(session, *key)
                except IntegrityError:           # another process took this version
                    files.remove(written.rel_path)
                    if attempt == 2:
                        raise
                    continue
                except BaseException:
                    files.remove(written.rel_path)
                    raise
                for p in pruned:
                    files.remove(p)
                break
        with self._lock:
            self.written.append(aid)
            if kind in self.force_kinds:
                self._forced.add((kind, subject))
        log.info("stored model %s %s/%s/%s v%d (%s, %d bytes)", aid, self.asset_id, kind,
                 subject, version, why, written.size_bytes)
        return aid

    # ------------------------------------------------------------------ convenience
    def get_or_fit(self, kind: str, subject: str, fit: Callable[[], object], *,
                   to_payload: Callable[[object], tuple[dict, dict]],
                   from_payload: Callable[[dict, dict], object], schema_version=None,
                   **put_kwargs):
        """Load the state if valid, else ``fit()`` it and store it. Returns the state."""
        hit = self.get(kind, subject, schema_version=schema_version, **put_kwargs)
        if hit is not None:
            try:
                return from_payload(*hit)
            except Exception:
                log.exception("stored %s/%s could not be restored; refitting", kind, subject)
                self._pending[(kind, subject)] = "restore_failed"
        state = fit()
        meta, arrays = to_payload(state)
        self.put(kind, subject, meta, arrays, schema_version=schema_version, **put_kwargs)
        return state


# stale/miss reason -> the artifact ``reason`` recorded on the refitted version
_ARTIFACT_REASON = {"training_data_changed": "data_changed", "refit_due": "scheduled_refit",
                    "scheduled": "scheduled_refit", "checksum_mismatch": "checksum_mismatch",
                    "load_failed": "load_failed", "schema_changed": "schema_changed"}
REASON_CODES = {"first_fit", "scheduled_refit", "manual", "code_changed", "data_changed",
                "sensor_set_changed", "schema_changed", "checksum_mismatch", "load_failed",
                "restore_failed"}


def artifact_reason(reason: str) -> str:
    """A reason code the UI knows; free text (e.g. a retrain request's reason) -> "manual"."""
    r = _ARTIFACT_REASON.get(reason, reason)
    return r if r in REASON_CODES else "manual"


_on_due: Callable[[str, str], None] | None = None


def set_on_due(fn: Callable[[str, str], None] | None) -> None:
    """Hook for due models served by attached stores (the analytics service queues a job)."""
    global _on_due
    _on_due = fn


def attach(ad) -> ModelStore:
    """The accessor's store (one per AssetData, memoised), also set as ``ad.model_store``,
    which the analytics use when a call does not pass ``store=``."""
    from . import jobs

    def build() -> ModelStore:
        st = ModelStore(ad, on_due=lambda a, k: _on_due and _on_due(a, k),
                        retrain_code=jobs.retrain_code)
        ad.model_store = st
        return st

    return ad.memo(("modelstore",), build)


def is_due(row: ModelArtifactRow, data_end=None, now: datetime | None = None) -> bool:
    """Past its refit date (wall clock), or ``refit cadence`` days of data after its fit."""
    now = now or datetime.now(UTC)
    due_at = _aware(row.refit_due_at)
    if due_at is not None and now >= due_at:
        return True
    if data_end is not None and row.data_end is not None:
        new = _utc(data_end) - _aware(row.data_end)
        return new >= timedelta(days=refit_days(row.kind))
    return False


def _iso(t) -> str | None:
    t = _utc(t)
    return None if t is None else t.isoformat()


def _restore(obj):
    """Inverse of ``_jsonable`` for non-finite floats."""
    if isinstance(obj, dict):
        if set(obj) == {"__float__"}:
            return float(obj["__float__"])
        return {k: _restore(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_restore(v) for v in obj]
    return obj


def _jsonable(obj):
    """ML meta -> JSON types (numpy scalars, timestamps); arrays belong in ``arrays``."""
    if isinstance(obj, dict):
        return {str(k): _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, list | tuple):
        return [_jsonable(v) for v in obj]
    if isinstance(obj, np.bool_):
        return bool(obj)
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, float | np.floating):
        f = float(obj)
        return f if np.isfinite(f) else {"__float__": repr(f)}
    if isinstance(obj, pd.Timestamp | datetime):
        return pd.Timestamp(obj).isoformat()
    if isinstance(obj, np.ndarray):
        raise ValueError("numpy arrays belong in `arrays`, not in `meta`")
    return obj
