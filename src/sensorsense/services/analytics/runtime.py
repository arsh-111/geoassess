"""Shared runtime of the analytics use cases: accessor loading, the model store and
replay cache hooks, single-flight memoisation and error mapping.

Results are memoised on the ``AssetData`` instance, which the sensors service keeps per
(asset, data version): any write to the asset's sensors or readings invalidates them.
"""

from __future__ import annotations

import logging
import threading
from datetime import UTC, datetime, timedelta

import numpy as np
import pandas as pd

from ...analytics.accessor import AssetData
from ...modelstore import ModelStore
from ...modelstore import attach as attach_store
from ...modelstore import jobs as model_jobs
from ...modelstore import registry as model_registry
from ...modelstore import store as model_store_mod
from ..assets import service as assets
from ..common.errors import Invalid, NotFound
from ..sensors import service as sensors
from . import ml, replay_cache

log = logging.getLogger("sensorsense.analytics")
CUMULATIVE_KINDS = {"inclinometer", "gnss", "prism", "extensometer", "settlement_point",
                    "convergence"}


# --------------------------------------------------------------------------- helpers
def jsonable(obj):
    """Plain JSON types (numpy scalars -> python, NaN/inf -> None, Timestamps -> ISO)."""
    if isinstance(obj, dict):
        return {str(k): jsonable(v) for k, v in obj.items()}
    if isinstance(obj, list | tuple):
        return [jsonable(v) for v in obj]
    if isinstance(obj, np.bool_ | bool):
        return bool(obj)
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, float | np.floating):
        return float(obj) if np.isfinite(obj) else None
    if isinstance(obj, pd.Timestamp | datetime):
        return _dt(obj).isoformat()
    return obj


def _dt(value) -> datetime:
    t = pd.Timestamp(value)
    t = t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")
    return t.to_pydatetime()


def _stamps(index: pd.DatetimeIndex) -> list[datetime]:
    secs = index.values.astype("datetime64[s]").astype(np.int64)
    return [datetime.fromtimestamp(int(t), UTC) for t in secs]


def _clean(values, digits: int = 4) -> list[float | None]:
    return [None if v is None or not np.isfinite(v) else round(float(v), digits)
            for v in np.asarray(values, dtype=float)]


def load(asset_id: str) -> AssetData:
    return sensors.load_asset_data(asset_id)          # its model store is attached


# --------------------------------------------------------------------------- model store
# One ModelStore per AssetData (asset + data version), memoised on the accessor. It is passed
# as ``store=`` to every analytics entry point whose signature accepts it (ml.call drops it
# otherwise), so fitted baselines / behaviour references are loaded instead of refitted.
DUE_RETRY = timedelta(minutes=10)


def _queue_due_refit(asset_id: str, kind: str) -> None:
    """A served model is past its refit date: refit it in the background (not too often)."""
    last = model_jobs.last(asset_id)
    if last is not None and (not last.done or
                             datetime.now(UTC) - last.finished_at < DUE_RETRY):
        return
    model_jobs.submit(asset_id, [kind], "scheduled_refit", stale_code="refit_due",
                      on_queued=_mark_stale)


def _mark_stale(job) -> None:
    """R-frontend-1: queued kinds are ``stale`` (reason = the job's code) until refitted."""
    model_registry.mark_for_retrain(job.asset_id, job.kinds, job.stale_code)


def model_store(ad: AssetData) -> ModelStore:
    """The accessor's store, also attached as ``ad.model_store`` (``modelstore.attach``)."""
    return attach_store(ad)


def _call(fn, ad: AssetData, *args, **kwargs):
    """``fn(ad, *args, **kwargs)`` with ``store=`` when ``fn`` accepts it."""
    return ml.call(fn, ad, *args, store=model_store(ad), **kwargs)


def _replayed(fn, ad: AssetData, *args, **kwargs):
    """``_call`` with ``results_cache=`` (the persisted replay cache, see ``replay_cache``)
    when ``fn`` accepts it; the replays it put are persisted after the call, under the final
    active-models token."""
    if not ml.accepts(fn, "results_cache"):
        return _call(fn, ad, *args, **kwargs)
    cache = replay_cache.for_accessor(ad)
    try:
        return _call(fn, ad, *args, results_cache=cache, **kwargs)
    finally:
        _flush_replays(ad)


def _flush_replays(ad: AssetData) -> None:
    """Persist replays put into the accessor's cache (the analytics may keep using it, e.g.
    attached as ``ad.results_cache``, from later calls such as the status rows)."""
    for cache in {id(c): c for c in (getattr(ad, "results_cache", None),
                                     getattr(ad, "_memo", {}).get(("replay_cache",)))
                  if isinstance(c, replay_cache.ReplayCache)}.values():
        try:
            cache.flush()
        except Exception:  # a cache must never break the request
            log.exception("persisting the replays of %s failed", ad.asset_id)


def _code(ad: AssetData, code: str, response_only: bool = False) -> str:
    c = str(code).strip().upper()
    if not ad.has(c):
        raise NotFound(f"sensor '{code}' not found on asset '{ad.asset_id}'")
    if response_only and ad.spec(c).role == "driver":
        raise Invalid(f"{c} measures a driver; this analysis applies to response instruments "
                      f"(e.g. {next(iter(ad.list_codes(False)), 'a piezometer')})")
    return c


def _run(fn, *args, **kwargs):
    """Analytics raise ValueError for unusable input -> 422."""
    try:
        return fn(*args, **kwargs)
    except ValueError as exc:
        raise Invalid(str(exc)) from exc


# --------------------------------------------------------------------------- memo
_flights: dict[tuple, threading.Lock] = {}
_flights_lock = threading.Lock()


def _memo_once(ad: AssetData, key, fn, persist: bool = False):
    """ad.memo with single-flight: concurrent callers of the same slow analysis (e.g. the
    background evaluator and a page load) wait for one computation instead of repeating it.
    persist also stores the JSON result per data version in the database, so a restart
    does not recompute slow asset-level analyses (behaviour, alert history)."""
    fk = (ad.asset_id, ad.version, key)
    with _flights_lock:
        lock = _flights.get(fk)
        if lock is None:
            if len(_flights) > 512:            # drop locks of old data versions
                for k in [k for k, v in _flights.items() if not v.locked()]:
                    del _flights[k]
            lock = _flights[fk] = threading.Lock()
    if persist:
        inner = fn

        def fn():
            name = "/".join(str(k) for k in key)
            hit = assets.load_cached_result(ad.asset_id, name, ad.version)
            if hit is not None:
                return hit
            value = inner()
            assets.save_cached_result(ad.asset_id, name, ad.version, value)
            return value

    with lock:
        return ad.memo(key, fn)


def _parse_time(value: str | None, name: str) -> datetime | None:
    if value is None or str(value).strip() == "":
        return None
    try:
        return _dt(pd.Timestamp(str(value).strip()))
    except (ValueError, TypeError) as exc:
        raise Invalid(f"{name} is not an ISO-8601 timestamp: {value!r}") from exc


def _refit(asset_id: str, kinds: list[str], reason: str) -> dict:
    """The model-store job runner. Imported at call time: model_admin builds on this
    module, so a module-level import would be circular."""
    from .model_admin import refit_models

    return refit_models(asset_id, kinds, reason)


model_jobs.set_runner(_refit)
model_store_mod.set_on_due(_queue_due_refit)
