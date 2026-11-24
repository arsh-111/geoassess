"""Assets use cases: list, create (optionally from a demo template), update, delete, BIM model,
demo seeding. No HTTP types here; errors are ``common.errors`` domain errors."""

from __future__ import annotations

import logging
import os
import re
import secrets
import threading
import time
from datetime import UTC, datetime

import numpy as np
import pandas as pd

from ...contracts import schemas as s
from ...contracts.catalog import ASSET_TYPE_INFO, ASSET_TYPES
from ...db import session_scope
from ...db.models import Asset, GroundTruthEventRow
from ..common.errors import Conflict, Invalid, NotFound
from . import repository as repo
from . import templates

log = logging.getLogger("sensorsense.assets")

DEMO_ASSETS: list[dict] = [
    {"id": "demo-dam", "name": "Lago Verde Dam", "type": "dam", "seed": 7},
    {"id": "demo-mine", "name": "North Ridge Pit", "type": "mine", "seed": 11},
    {"id": "demo-lake", "name": "Clearwater Lake Shore", "type": "lake", "seed": 23},
    {"id": "demo-metro", "name": "Central Metro Station", "type": "metro_station", "seed": 31},
    {"id": "demo-airport", "name": "Riverside Airport", "type": "airport", "seed": 42},
]
SEED_MARKER = "demo_seeded"
_create_lock = threading.Lock()


# --------------------------------------------------------------------------- helpers
def slugify(name: str, asset_type: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:56].strip("-")
    if len(slug) < 2 or not slug[0].isalnum():
        slug = asset_type.replace("_", "-")
    return slug


def _unique_slug(session, base: str) -> str:
    taken = repo.ids(session)
    if base not in taken:
        return base
    i = 2
    while f"{base}-{i}" in taken:
        i += 1
    return f"{base}-{i}"


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _ts(seconds: int | None) -> datetime | None:
    return None if seconds is None else datetime.fromtimestamp(int(seconds), UTC)


def _extent(model: dict | None) -> dict:
    lo, hi = np.full(3, np.inf), np.full(3, -np.inf)
    for el in (model or {}).get("elements", []):
        mesh = el.get("mesh")
        if mesh and mesh.get("positions"):
            p = np.asarray(mesh["positions"], dtype=float).reshape(-1, 3)
            lo, hi = np.minimum(lo, p.min(axis=0)), np.maximum(hi, p.max(axis=0))
        ws = el.get("water_surface")
        if ws and ws.get("polygon"):
            p = np.asarray(ws["polygon"], dtype=float)
            lo[:2], hi[:2] = np.minimum(lo[:2], p.min(axis=0)), np.maximum(hi[:2], p.max(axis=0))
    if not np.isfinite(lo).all():
        lo, hi = np.where(np.isfinite(lo), lo, -100.0), np.where(np.isfinite(hi), hi, 100.0)
    return {k: [round(float(lo[i]), 3), round(float(hi[i]), 3)]
            for i, k in enumerate(("east", "north", "up"))}


def get_or_404(session, asset_id: str) -> Asset:
    asset = repo.get(session, asset_id)
    if asset is None:
        raise NotFound(f"asset '{asset_id}' not found")
    return asset


def exists(asset_id: str) -> bool:
    with session_scope() as session:
        return repo.get(session, asset_id) is not None


def bump_version(session, asset_id: str) -> None:
    repo.bump_version(session, asset_id)


def version(asset_id: str) -> int:
    with session_scope() as session:
        v = repo.version(session, asset_id)
    if v is None:
        raise NotFound(f"asset '{asset_id}' not found")
    return v


def asset_type(asset_id: str) -> str:
    with session_scope() as session:
        return get_or_404(session, asset_id).type


def cached_status(asset_id: str) -> tuple[int, dict | None]:
    """(data_version, persisted status for that version or None)."""
    with session_scope() as session:
        a = get_or_404(session, asset_id)
        ok = a.status_cache is not None and a.status_version == a.data_version
        return a.data_version, (a.status_cache if ok else None)


def save_status(asset_id: str, version: int, status: dict) -> None:
    with session_scope() as session:
        repo.save_status(session, asset_id, version, status)


def ground_truth(asset_id: str) -> list[dict]:
    with session_scope() as session:
        get_or_404(session, asset_id)
        return [{"event_id": e.event_id, "category": e.category, "start": _aware(e.start),
                 "description": e.description, "expected": e.expected}
                for e in repo.events(session, asset_id)]


# --------------------------------------------------------------------------- views
def _status_summary(asset_id: str) -> tuple[s.StatusCounts, str]:
    from ..analytics import service as analytics  # lazy: analytics depends on assets

    try:
        rows = analytics.status_by_code(asset_id)
    except NotFound:
        raise
    except Exception:  # analytics must never break the inventory views
        log.exception("status computation failed for %s", asset_id)
        rows = {}
    counts = {"OK": 0, "WATCH": 0, "ALERT": 0, "UNKNOWN": 0}
    for r in rows.values():
        counts[r["status"]] += 1
    if counts["ALERT"]:
        overall = "ALERT"
    elif counts["WATCH"]:
        overall = "WATCH"
    elif counts["OK"]:
        overall = "OK"
    else:
        overall = "UNKNOWN"
    return s.StatusCounts(**counts), overall


def _summary_fields(a: Asset, sensor_count: int) -> dict:
    counts, overall = _status_summary(a.id)
    return {"id": a.id, "name": a.name, "type": a.type,
            "location": s.GeoPoint(longitude=a.lon, latitude=a.lat, height=a.height),
            "description": a.description, "sensor_count": sensor_count,
            "status_counts": counts, "overall_status": overall,
            "updated_at": _aware(a.updated_at)}


def list_assets(asset_type: str | None = None, q: str | None = None) -> s.AssetPage:
    if asset_type is not None and asset_type not in ASSET_TYPES:
        raise Invalid(f"type must be one of {', '.join(ASSET_TYPES)}")
    from ..sensors import service as sensors

    with session_scope() as session:
        assets = repo.list_assets(session, asset_type, q.strip() if q else None)
    counts = sensors.counts_by_asset()
    items = [s.AssetSummary(**_summary_fields(a, counts.get(a.id, 0))) for a in assets]
    return s.AssetPage(items=items, total=len(items))


def get_asset(asset_id: str) -> s.AssetDetail:
    from ..sensors import service as sensors

    with session_scope() as session:
        a = get_or_404(session, asset_id)
    info = sensors.inventory(asset_id)
    return s.AssetDetail(**_summary_fields(a, info["count"]),
                         created_at=_aware(a.created_at), datum_level=a.datum_level,
                         extent=s.Extent(**(a.extent or _extent(None))),
                         drivers=info["drivers"], data_start=_ts(info["start"]),
                         data_end=_ts(info["end"]))


def get_model(asset_id: str) -> dict:
    with session_scope() as session:
        get_or_404(session, asset_id)
        model = repo.get_model(session, asset_id)
    if model is None:
        raise NotFound(f"asset '{asset_id}' has no BIM model")
    return model


# --------------------------------------------------------------------------- writes
def create_asset(body: s.AssetCreate, asset_id: str | None = None,
                 detail: bool = True) -> s.AssetDetail | str:
    with session_scope() as session:
        if repo.name_taken(session, body.name):
            raise Conflict(f"an asset named '{body.name}' already exists")
        if asset_id and repo.get(session, asset_id) is not None:
            raise Conflict(f"asset '{asset_id}' already exists")
    template = templates.get_template(body.type)
    origin = None if body.location is None else (body.location.longitude,
                                                  body.location.latitude, body.location.height)
    seed = body.seed if body.seed is not None else secrets.randbelow(2**31 - 1)
    days = int(os.getenv("SENSORSENSE_DEMO_DAYS", "730"))
    t0 = time.perf_counter()
    gen = template.generate(name=body.name, origin=origin, seed=seed, days=days)
    t_gen = time.perf_counter() - t0
    if origin is None:
        origin = tuple(gen.origin)
    model = dict(gen.bim_model)
    model["site"] = {**model.get("site", {}),
                     "origin": {"longitude": origin[0], "latitude": origin[1],
                                "height": origin[2]}}
    model = s.BimModel.model_validate(model).model_dump(mode="json")

    from ..sensors import service as sensors

    with _create_lock, session_scope() as session:
        if repo.name_taken(session, body.name):
            raise Conflict(f"an asset named '{body.name}' already exists")
        aid = asset_id or _unique_slug(session, slugify(body.name, body.type))
        asset = Asset(id=aid, name=body.name, type=body.type, lon=origin[0], lat=origin[1],
                      height=origin[2], datum_level=float(gen.datum_level),
                      description=body.description or gen.description or
                      ASSET_TYPE_INFO[body.type]["description"],
                      seed=seed, extent=_extent(model), data_version=1)
        repo.add(session, asset)
        repo.set_model(session, aid, model)
        n_readings = 0
        if body.with_demo_data:
            n_readings = sensors.persist_generated(session, aid, gen.sensors, gen.readings)
            repo.add_events(session, [
                GroundTruthEventRow(asset_id=aid, event_id=e.event_id, category=e.category,
                                    start=_aware(pd.Timestamp(e.start).to_pydatetime()),
                                    description=e.description,
                                    expected=dict(e.expected_cause))
                for e in gen.events])
    log.info("created asset %s (%s): generate %.1fs, %d readings, total %.1fs", aid,
             body.type, t_gen, n_readings, time.perf_counter() - t0)
    return get_asset(aid) if detail else aid


def update_asset(asset_id: str, body: s.AssetUpdate) -> s.AssetDetail:
    with session_scope() as session:
        a = get_or_404(session, asset_id)
        if body.name is not None:
            if repo.name_taken(session, body.name, exclude=asset_id):
                raise Conflict(f"an asset named '{body.name}' already exists")
            a.name = body.name
        if body.description is not None:
            a.description = body.description
        if body.location is not None:
            a.lon, a.lat, a.height = (body.location.longitude, body.location.latitude,
                                      body.location.height)
            model = repo.get_model(session, asset_id)
            if model is not None:
                model = {**model, "site": {**model["site"],
                                           "origin": body.location.model_dump()}}
                repo.set_model(session, asset_id, model)
        a.updated_at = datetime.now(UTC)
    return get_asset(asset_id)


def delete_asset(asset_id: str) -> None:
    with session_scope() as session:
        a = get_or_404(session, asset_id)
        repo.delete(session, a)
    from ..sensors import service as sensors

    sensors.forget(asset_id)


# --------------------------------------------------------------------------- seeding
def seed_demo_assets(warm: bool = True) -> list[str]:
    """Create the five demo assets that are missing (idempotent). Returns the ids created.

    The marker in ``meta`` records completion, so assets a user deletes later are not
    re-created on the next start.
    """
    with session_scope() as session:
        if repo.get_meta(session, SEED_MARKER):
            return []
        existing = repo.ids(session)
    created = []
    for demo in DEMO_ASSETS:
        if demo["id"] in existing:
            continue
        t0 = time.perf_counter()
        try:
            create_asset(s.AssetCreate(name=demo["name"], type=demo["type"],
                                       seed=demo["seed"], with_demo_data=True),
                         asset_id=demo["id"], detail=False)
        except Conflict:
            continue
        created.append(demo["id"])
        log.info("seeded %s in %.1fs", demo["id"], time.perf_counter() - t0)
    with session_scope() as session:
        repo.set_meta(session, SEED_MARKER, datetime.now(UTC).isoformat())
    if warm:
        warm_status([d["id"] for d in DEMO_ASSETS])
    return created


def warm_status(asset_ids: list[str]) -> None:
    """Compute and persist status so the first tile view is fast."""
    from ..analytics import service as analytics

    for aid in asset_ids:
        try:
            analytics.status_by_code(aid)
        except Exception:  # best effort
            log.exception("warming status of %s failed", aid)
