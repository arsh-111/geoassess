"""Model store API: list, retrain (background job) and scheduled refits."""

from __future__ import annotations

import time

from ...analytics import conformal, health, lag
from ...analytics.accessor import AssetData
from ...contracts import schemas as s
from ...contracts.catalog import DRIVERS
from ...db import session_scope
from ...modelstore import KINDS as MODEL_KINDS
from ...modelstore import jobs as model_jobs
from ...modelstore import registry as model_registry
from ..assets import service as assets
from ..common.errors import Invalid, NotFound
from ..sensors import service as sensors
from . import ml
from .alerts import evaluate_asset
from .runtime import _call, _mark_stale, _replayed, load, log, model_store
from .service import asset_verdicts

# Kinds a full retrain covers; lag / forecast are added when the asset has stored ones.
CORE_KINDS = ["baseline", "behaviour_reference", "departure_reference"]
FORECAST_HORIZON = 72          # the horizon refits use (the forecast state covers all horizons)


def list_models(asset_id: str) -> s.ModelStoreSummary:
    with session_scope() as session:
        created = assets.get_or_404(session, asset_id).created_at
    return model_registry.summary(asset_id, created_after=created)


def retrain_models(asset_id: str, body: s.RetrainRequest) -> s.RetrainResult:
    if not assets.exists(asset_id):
        raise NotFound(f"asset '{asset_id}' not found")
    if body.kinds is not None and not body.kinds:
        raise Invalid("kinds must not be empty (omit it to retrain every kind)")
    present = model_registry.kinds_present(asset_id)
    kinds = ([k for k in MODEL_KINDS if k in set(body.kinds)] if body.kinds is not None else
             [k for k in MODEL_KINDS if k in CORE_KINDS or k in present])
    reason = (body.reason or "manual").strip() or "manual"
    job, queued = model_jobs.submit(asset_id, kinds, reason, stale_code="manual",
                                    on_queued=_mark_stale)
    if not queued:
        state = "running" if job.started_at is not None else "queued"
        return s.RetrainResult(
            asset_id=asset_id, queued_kinds=[], queued_at=job.queued_at,
            message=f"A retrain of {asset_id} is already {state} (since "
                    f"{job.queued_at.isoformat(timespec='seconds')}, kinds: "
                    f"{', '.join(job.kinds)}); this request was not queued. "
                    "GET /models shows the new versions when it is done.")
    return s.RetrainResult(
        asset_id=asset_id, queued_kinds=kinds, queued_at=job.queued_at,
        message=f"Refit of {len(kinds)} model kind(s) queued ({reason}); it runs in the "
                "background. GET /models shows the new versions when it is done.")


def refit_models(asset_id: str, kinds: list[str], reason: str) -> dict:
    """Refit ``kinds`` of one asset now (the background job's work).

    The cached accessor is dropped first, so the analyses run on a fresh one whose store is in
    force mode for ``kinds``: every model of those kinds met on the way is fitted and stored as
    a new version. The new active ids change the models token, which makes the persisted
    status / behaviour / alert results misses; ``evaluate_asset`` then recomputes and persists
    them with the new models (warm caches)."""
    t0 = time.perf_counter()
    kinds = list(kinds)
    sensors.forget(asset_id)
    ad = load(asset_id)
    store = model_store(ad)
    store.force(kinds, reason)
    if "baseline" in kinds:
        for c in ad.list_codes(include_drivers=False):
            try:
                _call(health.try_baseline, ad, c)
            except Exception:
                log.exception("refit of %s/%s baseline failed", asset_id, c)
    if {"behaviour_reference", "departure_reference"} & set(kinds):
        fn = ml.entry("behaviour", "assess")
        if fn is not None:
            try:
                _replayed(fn, ad, window_days=14, verdicts=asset_verdicts(asset_id))
            except ValueError:
                log.warning("behaviour of %s cannot be fitted", asset_id)
    if "lag" in kinds:
        for code, driver in _lag_subjects(ad):
            try:
                _call(lag.analyze_lag, ad, code, driver)
            except ValueError:
                log.info("lag %s|%s of %s cannot be fitted", code, driver, asset_id)
            except Exception:
                log.exception("refit of %s lag %s|%s failed", asset_id, code, driver)
    if "forecast" in kinds:
        fc = getattr(conformal, "forecast", None) or conformal.forecast_cqr
        for code in _forecast_subjects(ad):
            try:
                _call(fc, ad, code, FORECAST_HORIZON)
            except ValueError:
                log.info("forecast %s of %s cannot be fitted", code, asset_id)
            except Exception:
                log.exception("refit of %s forecast %s failed", asset_id, code)
    leftover = model_registry.finish_retrain(asset_id, kinds, store_code(asset_id))
    summary = evaluate_asset(asset_id)
    return {"written": len(store.written), "kinds": kinds, "not_refitted": leftover,
            "seconds": round(time.perf_counter() - t0, 2),
            "warnings": len(summary.get("warnings", []))}


def _stored_subjects(asset_id: str, kind: str) -> list[str]:
    """Subjects of ``kind`` with a model the registry still tracks (active, stale, failed)."""
    from ...modelstore import repository as model_repo

    with session_scope() as session:
        rows = model_repo.for_asset(session, asset_id)
    return sorted({r.subject for r in rows if r.kind == kind and r.status != "superseded"
                   and r.stale_reason not in ("sensor_deleted", "asset_deleted")})


def _lag_subjects(ad: AssetData) -> list[tuple[str, str]]:
    """(code, driver) pairs to refit: those stored before, else every response instrument x
    every driver the asset measures."""
    stored = _stored_subjects(ad.asset_id, "lag")
    out = []
    for sub in stored:
        code, _, driver = sub.partition("|")
        if ad.has(code) and driver in ad.driver_sensors:
            out.append((code, driver))
    if stored or not ml.accepts(lag.analyze_lag, "store"):  # nothing to store otherwise
        return out
    return [(c, d) for c in ad.list_codes(include_drivers=False) for d in ad.drivers
            if d in DRIVERS]


def _forecast_subjects(ad: AssetData) -> list[str]:
    stored = _stored_subjects(ad.asset_id, "forecast")
    fc = getattr(conformal, "forecast", None) or conformal.forecast_cqr
    if stored or not ml.accepts(fc, "store"):
        return [c for c in stored if ad.has(c)]
    return ad.list_codes(include_drivers=False)


def refit_due(asset_id: str) -> list[str]:
    """Refit (synchronously, in the caller's thread) the kinds whose models are due."""
    ad = load(asset_id)
    kinds = model_registry.due_kinds(asset_id, ad.data_range()[1])
    if kinds:
        model_jobs.run_now(asset_id, kinds, "scheduled_refit", stale_code="refit_due",
                           on_queued=_mark_stale)
    return kinds


def store_code(asset_id: str) -> str:
    j = model_jobs.last(asset_id)
    return j.stale_code if j is not None else "manual"
