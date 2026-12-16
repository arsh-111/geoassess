"""Registry-level operations: summaries, cache tokens and lifecycle hooks (asset / sensor
deletion, asset re-creation)."""

from __future__ import annotations

import hashlib
import logging
from datetime import UTC, datetime, timedelta

from ..contracts import schemas as s
from ..db import session_scope
from ..db.models import ModelArtifactRow
from . import files
from . import repository as repo
from .hitcounts import counters
from .store import ASSET_KINDS, KINDS, _aware, refit_days

log = logging.getLogger("sensorsense.modelstore")

_STATUS_ORDER = {"active": 0, "stale": 1, "failed": 2, "superseded": 3}


def to_schema(r: ModelArtifactRow) -> s.ModelArtifact:
    return s.ModelArtifact(
        id=r.id, asset_id=r.asset_id, kind=r.kind, subject=r.subject, version=r.version,
        status=r.status, trained_at=_aware(r.trained_at), train_start=_aware(r.train_start),
        train_end=_aware(r.train_end), n_samples=r.n_samples,
        code_fingerprint=r.code_fingerprint, data_fingerprint=r.data_fingerprint,
        size_bytes=int(r.size_bytes or 0), sha256=r.sha256, metrics=dict(r.metrics or {}),
        reason=r.reason, stale_reason=r.stale_reason)


def summary(asset_id: str, created_after: datetime | None = None) -> s.ModelStoreSummary:
    """Artifacts of the asset: active and stale first, newest first within each status."""
    with session_scope() as session:
        rows = repo.for_asset(session, asset_id)
    if created_after is not None:       # rows left over from a deleted asset with this id
        rows = [r for r in rows if _aware(r.trained_at) >= _aware(created_after)]
    rows.sort(key=lambda r: (-_aware(r.trained_at).timestamp(), r.kind, r.subject))
    rows.sort(key=lambda r: _STATUS_ORDER.get(r.status, 9))
    active = [r for r in rows if r.status == "active"]
    due = [_aware(r.refit_due_at) or _aware(r.trained_at) + timedelta(days=refit_days(r.kind))
           for r in active]
    c = counters.get(asset_id)                  # persisted (survive restarts)
    loads = c["hits"] + c["misses"]
    return s.ModelStoreSummary(
        asset_id=asset_id, artifacts=[to_schema(r) for r in rows], active=len(active),
        stale=sum(r.status in ("stale", "failed") for r in rows),
        total_bytes=sum(int(r.size_bytes or 0) for r in rows if r.path),
        next_scheduled_refit=min(due) if due else None,
        last_hit_ratio=None if loads == 0 else round(c["hits"] / loads, 4),
        hits=c["hits"], misses=c["misses"], counters_since=c["since"])


def models_token(asset_id: str) -> str:
    """Short hash of the asset's active artifact ids ("none" without any). Part of the keys of
    persisted results (status, behaviour, alerts), so a refit makes them cache misses."""
    with session_scope() as session:
        rows = sorted(repo.active_token_rows(session, asset_id))
    if not rows:
        return "none"
    blob = ";".join(f"{k}/{sub}/{i}" for k, sub, i, _ in rows)
    return hashlib.sha256(blob.encode()).hexdigest()[:12]


def kinds_present(asset_id: str) -> list[str]:
    with session_scope() as session:
        rows = repo.active_for_asset(session, asset_id)
    present = {r.kind for r in rows}
    return [k for k in KINDS if k in present]


def due_kinds(asset_id: str, data_end=None) -> list[str]:
    """Kinds with an active artifact past its refit date."""
    from .store import is_due

    with session_scope() as session:
        rows = repo.active_for_asset(session, asset_id)
    now = datetime.now(UTC)
    return [k for k in KINDS if any(r.kind == k and is_due(r, data_end, now) for r in rows)]


# --------------------------------------------------------------------------- retrain marks
def mark_for_retrain(asset_id: str, kinds, code: str) -> int:
    """Active artifacts of ``kinds`` -> stale with ``code`` until their refit is written
    (R-frontend-1: the UI treats a retrain as finished when nothing is stale)."""
    with session_scope() as session:
        return repo.mark_active_stale(session, asset_id, kinds, code)


def finish_retrain(asset_id: str, kinds, code: str) -> int:
    """After the job: what it did not refit is not left stale forever -> failed/fit_failed."""
    with session_scope() as session:
        return repo.stale_with(session, asset_id, kinds, code, "failed", "fit_failed")


# --------------------------------------------------------------------------- lifecycle hooks
def on_asset_deleted(asset_id: str) -> int:
    """Mark every artifact of the asset stale and remove its files. Returns the row count."""
    with session_scope() as session:
        rows = repo.mark_where(session, asset_id, "asset_deleted")
        for r in rows:
            r.path = None
    files.remove_tree(files.asset_dir(asset_id))
    counters.reset(asset_id)
    return len(rows)


def on_sensor_deleted(asset_id: str, code: str) -> int:
    """Artifacts of the sensor (its baseline, forecast, lags) -> stale + files removed;
    asset-level artifacts -> stale (their sensor set changed)."""
    code = code.upper()
    with session_scope() as session:
        own = repo.mark_where(session, asset_id, "sensor_deleted", subjects=[code],
                              subject_prefixes=[code + "|"])
        paths = [r.path for r in own if r.path]
        for r in own:
            r.path = None
        asset_level = repo.mark_where(session, asset_id, "sensor_set_changed",
                                      kinds=sorted(ASSET_KINDS))
    for p in paths:
        files.remove(p)
    return len(own) + len(asset_level)


def on_asset_created(asset_id: str, before: datetime | None = None) -> None:
    """A new asset reusing a deleted asset's id starts with an empty registry: rows (and any
    files) trained before ``before`` (the new asset's creation time) are deleted."""
    with session_scope() as session:
        paths = repo.purge_asset(session, asset_id, before=_aware(before))
    for p in paths:
        files.remove(p)
    if before is not None and paths:        # counters of the deleted asset with this id
        counters.reset(asset_id)
