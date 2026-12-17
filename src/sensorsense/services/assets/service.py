"""Assets use cases: list, create (optionally from a demo template), update, delete, BIM model,
demo seeding. No HTTP types here; errors are ``common.errors`` domain errors."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from ...contracts import schemas as s
from ...contracts.catalog import ASSET_TYPE_INFO, ASSET_TYPES
from ...db import session_scope
from ...db.models import Asset, ExternalModelRow, GroundTruthEventRow
from ...modelstore import jobs as model_jobs
from ...modelstore import registry as model_registry
from ..common import auth
from ..common.errors import Conflict, Invalid, NotFound
from ..common.fingerprint import analytics_fingerprint
from . import library, templates
from . import repository as repo

log = logging.getLogger("sensorsense.assets")

DEMO_ASSETS: list[dict] = [
    {"id": "demo-dam", "name": "Lago Verde Dam", "type": "dam", "seed": 7},
    {"id": "demo-mine", "name": "North Ridge Pit", "type": "mine", "seed": 11},
    {"id": "demo-lake", "name": "Clearwater Lake Shore", "type": "lake", "seed": 23},
    {"id": "demo-metro", "name": "Central Metro Station", "type": "metro_station", "seed": 31},
    {"id": "demo-airport", "name": "Riverside Airport", "type": "airport", "seed": 42},
    {"id": "demo-tailings", "name": "Ridge Tailings Facility", "type": "tailings", "seed": 53},
]
SEED_MARKER = "demo_seeded"
MAX_EXTERNAL_MODELS = 50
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


# status_cache holds {_FP_KEY: fingerprint, _MODELS_KEY: active-models token, "rows": {...}};
# a plain row dict (written before the fingerprint existed), another fingerprint or another
# set of active models (a refit) is a miss and gets overwritten.
_FP_KEY = "__analytics_fingerprint__"
_MODELS_KEY = "__models__"


def models_token(asset_id: str) -> str:
    """Active model ids of the asset, hashed (model store): part of every persisted results
    key, so a refit turns status / behaviour / alert results into cache misses."""
    try:
        return model_registry.models_token(asset_id)
    except Exception:  # the registry must never break a request
        log.exception("model token of %s unavailable", asset_id)
        return "unknown"


def _may_cache(asset_id: str) -> bool:
    """Results computed while a refit job of the asset runs may mix old and new models: they
    are not persisted (except by the job itself)."""
    return model_jobs.in_job() or model_jobs.running(asset_id) is None


def cached_status(asset_id: str) -> tuple[int, dict | None]:
    """(data_version, persisted status for that version, analytics code and active models,
    or None)."""
    with session_scope() as session:
        a = get_or_404(session, asset_id)
        doc = a.status_cache
        ok = (isinstance(doc, dict) and a.status_version == a.data_version
              and doc.get(_FP_KEY) == analytics_fingerprint()
              and isinstance(doc.get("rows"), dict))
        version = a.data_version
    if ok and doc.get(_MODELS_KEY) != models_token(asset_id):
        ok = False
    return version, (doc["rows"] if ok else None)


def save_status(asset_id: str, version: int, status: dict) -> None:
    if not _may_cache(asset_id):
        return
    token = models_token(asset_id)          # after the computation: includes its first fits
    with session_scope() as session:
        repo.save_status(session, asset_id, version,
                         {_FP_KEY: analytics_fingerprint(), _MODELS_KEY: token,
                          "rows": status})


def _cache_key(asset_id: str, name: str) -> str:
    key = f"cache:{asset_id}:{name}"
    if len(key) <= 64:
        return key
    return f"cache:{asset_id[:30]}:#{hashlib.sha1(key.encode()).hexdigest()[:24]}"


def _cache_stamp(session, asset_id: str) -> tuple[int, str] | None:
    """(data_version, created_at): a re-created asset with the same id never reuses a stale
    cached result."""
    a = repo.get(session, asset_id)
    return None if a is None else (a.data_version, _aware(a.created_at).isoformat())


def load_cached_result(asset_id: str, name: str, version: int):
    """A persisted analytics result (JSON) for this data version and analytics code
    fingerprint, else None."""
    try:
        with session_scope() as session:
            stamp = _cache_stamp(session, asset_id)
            raw = repo.get_meta(session, _cache_key(asset_id, name))
        if raw is None or stamp is None or stamp[0] != version:
            return None
        doc = json.loads(raw)
        ok = (doc.get("version") == version and doc.get("created") == stamp[1]
              and doc.get("code") == analytics_fingerprint()
              and doc.get("models") == models_token(asset_id))
        return doc["result"] if ok else None
    except Exception:  # a cache must never break the request
        log.exception("reading cached %s of %s failed", name, asset_id)
        return None


def save_cached_result(asset_id: str, name: str, version: int, result) -> None:
    try:
        if not _may_cache(asset_id):
            return
        token = models_token(asset_id)
        with session_scope() as session:
            stamp = _cache_stamp(session, asset_id)
            if stamp is not None and stamp[0] == version:
                payload = json.dumps({"version": version, "created": stamp[1],
                                      "code": analytics_fingerprint(), "models": token,
                                      "result": result}, default=str)
                repo.set_meta(session, _cache_key(asset_id, name), payload)
    except Exception:
        log.exception("persisting %s of %s failed", name, asset_id)


def ground_truth(asset_id: str) -> list[dict]:
    with session_scope() as session:
        get_or_404(session, asset_id)
        return [{"event_id": e.event_id, "category": e.category, "start": _aware(e.start),
                 "description": e.description, "expected": e.expected,
                 "sensor_onsets": {k: _aware(datetime.fromisoformat(v))
                                   for k, v in (e.sensor_onsets or {}).items()}}
                for e in repo.events(session, asset_id)]


def _onsets(event) -> dict[str, str]:
    """GroundTruthEvent.sensor_onsets -> {code: ISO UTC} for the JSON column."""
    out = {}
    for code, t in (getattr(event, "sensor_onsets", None) or {}).items():
        out[str(code)] = _aware(pd.Timestamp(t).to_pydatetime()).isoformat()
    return out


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
            "updated_at": _aware(a.updated_at),
            "data_origin": a.data_origin or "synthetic", "source_ref": a.source_ref or ""}


def list_assets(asset_type: str | None = None, q: str | None = None) -> s.AssetPage:
    if asset_type is not None and asset_type not in ASSET_TYPES:
        raise Invalid(f"type must be one of {', '.join(ASSET_TYPES)}")
    from ..sensors import service as sensors

    with session_scope() as session:
        assets = repo.list_assets(session, asset_type, q.strip() if q else None, auth.org())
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
        placed = [_external(r) for r in repo.external_models(session, asset_id)]
    if model is None:
        raise NotFound(f"asset '{asset_id}' has no BIM model")
    return {**model, "external_models": [p.model_dump(mode="json") for p in placed]}


# --------------------------------------------------------------------------- model library
def _library_model(entry) -> s.LibraryModel | None:
    types = [t for t in entry.suggested_asset_types if t in ASSET_TYPES]
    try:
        return s.LibraryModel(id=entry.library_id, name=entry.name,
                              description=entry.description, format=entry.format,
                              licence=entry.licence, attribution=entry.attribution,
                              source_url=entry.source_url, suggested_asset_types=types,
                              size_bytes=entry.size_bytes,
                              available=library.is_available(entry))
    except ValueError:  # e.g. an unsupported format in the manifest
        log.warning("model library entry %s skipped (invalid)", entry.library_id)
        return None


def list_model_library(asset_type: str | None = None) -> list[s.LibraryModel]:
    if asset_type is not None and asset_type not in ASSET_TYPES:
        raise Invalid(f"asset_type must be one of {', '.join(ASSET_TYPES)}")
    out = []
    for entry in library.entries():
        if asset_type is not None and asset_type not in entry.suggested_asset_types:
            continue
        m = _library_model(entry)
        if m is not None:
            out.append(m)
    return sorted(out, key=lambda m: (not m.available, m.name.lower()))


def _external(row: ExternalModelRow) -> s.ExternalModel:
    return s.ExternalModel(id=row.id, library_id=row.library_id, name=row.name,
                           format=row.format, url=library.url_for(row.file_name, row.format),
                           position=s.LocalPosition(east=row.east, north=row.north, up=row.up),
                           heading_deg=row.heading_deg, scale=row.scale, licence=row.licence,
                           attribution=row.attribution)


def add_external_model(asset_id: str, body: s.ExternalModelCreate) -> s.ExternalModel:
    """Place a library model. Unknown library id -> 422; not downloaded (file missing) -> 409;
    more than MAX_EXTERNAL_MODELS on one asset -> 409."""
    with session_scope() as session:
        get_or_404(session, asset_id)
    entry = library.get_entry(body.library_id)
    if entry is None:
        raise Invalid(f"unknown library model '{body.library_id}' (see /api/v1/model-library)")
    if not library.is_available(entry):
        raise Conflict(f"library model '{entry.library_id}' is not downloaded on this server "
                       f"(run scripts/fetch_model_library.py)")
    heading = float(body.heading_deg) % 360.0
    with session_scope() as session:
        get_or_404(session, asset_id)
        if repo.count_external_models(session, asset_id) >= MAX_EXTERNAL_MODELS:
            raise Conflict(f"asset '{asset_id}' already has {MAX_EXTERNAL_MODELS} placed "
                           f"models; remove one first")
        row = ExternalModelRow(id=f"xm-{secrets.token_hex(5)}", asset_id=asset_id,
                               library_id=entry.library_id, name=entry.name,
                               format=entry.format, file_name=entry.file_name,
                               east=body.position.east, north=body.position.north,
                               up=body.position.up, heading_deg=heading,
                               scale=float(body.scale), licence=entry.licence,
                               attribution=entry.attribution)
        repo.add_external_model(session, row)
        return _external(row)


def remove_external_model(asset_id: str, model_id: str) -> None:
    with session_scope() as session:
        get_or_404(session, asset_id)
        row = repo.get_external_model(session, asset_id, model_id)
        if row is None:
            raise NotFound(f"placed model '{model_id}' not found on asset '{asset_id}'")
        repo.delete_external_model(session, row)


# --------------------------------------------------------------------------- writes
def create_asset(body: s.AssetCreate, asset_id: str | None = None,
                 detail: bool = True) -> s.AssetDetail | str:
    with session_scope() as session:
        if repo.name_taken(session, body.name, org=auth.org()):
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
        if repo.name_taken(session, body.name, org=auth.org()):
            raise Conflict(f"an asset named '{body.name}' already exists")
        aid = asset_id or _unique_slug(session, slugify(body.name, body.type))
        asset = Asset(id=aid, name=body.name, type=body.type, lon=origin[0], lat=origin[1],
                      height=origin[2], datum_level=float(gen.datum_level),
                      description=body.description or gen.description or
                      ASSET_TYPE_INFO[body.type]["description"],
                      seed=seed, extent=_extent(model), data_version=1,
                      data_origin="synthetic" if body.with_demo_data else "external",
                      org_id=auth.org() or auth.DEFAULT_ORG)
        repo.add(session, asset)
        repo.set_model(session, aid, model)
        n_readings = 0
        if body.with_demo_data:
            n_readings = sensors.persist_generated(session, aid, gen.sensors, gen.readings)
            from ..sensors import raw_service

            n_readings += raw_service.persist_generated_extras(session, aid, gen)
            repo.add_events(session, [
                GroundTruthEventRow(asset_id=aid, event_id=e.event_id, category=e.category,
                                    start=_aware(pd.Timestamp(e.start).to_pydatetime()),
                                    description=e.description,
                                    expected=dict(e.expected_cause),
                                    sensor_onsets=_onsets(e))
                for e in gen.events])
    # an id reused after a deletion starts with an empty model registry
    model_registry.on_asset_created(aid, before=asset.created_at)
    if body.with_demo_data:          # v0.6 design envelopes / TARP plans of the scenario
        from ..escalation import service as escalation

        try:
            seeded = escalation.seed_from_generated(aid, gen)
            if seeded["plans"] or seeded["envelopes"]:
                log.info("seeded design data of %s: %s", aid, seeded)
        except Exception:
            log.exception("seeding the design data of %s failed", aid)
    log.info("created asset %s (%s): generate %.1fs, %d readings, total %.1fs", aid,
             body.type, t_gen, n_readings, time.perf_counter() - t0)
    return get_asset(aid) if detail else aid


def update_asset(asset_id: str, body: s.AssetUpdate) -> s.AssetDetail:
    with session_scope() as session:
        a = get_or_404(session, asset_id)
        if body.name is not None:
            if repo.name_taken(session, body.name, exclude=asset_id, org=auth.org()):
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
        repo.delete_meta_prefix(session, f"cache:{asset_id}:")
        repo.delete_meta_prefix(session, f"tarp_wm:{asset_id}:")
    from ..sensors import service as sensors

    sensors.forget(asset_id)
    try:
        model_registry.on_asset_deleted(asset_id)   # artifacts -> stale, files removed
    except Exception:
        log.exception("model store clean-up of %s failed", asset_id)


# --------------------------------------------------------------------------- seeding
def seed_demo_assets(warm: bool = True) -> list[str]:
    """Create the demo assets that are missing (idempotent). Returns the ids created.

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


# --------------------------------------------------------------------------- realistic scene
SCENE_PREFIX = "/static/scene"


def scene_dir() -> Path:
    return Path(os.getenv("SENSORSENSE_SCENE_DIR", library.ROOT / "data" / "scene3d"))


def get_scene(asset_id: str) -> dict:
    kind = asset_type(asset_id)
    root = scene_dir() / kind
    try:
        version = json.loads((root / "current.json").read_text("utf-8"))["version"]
        manifest = json.loads((root / version / "manifest.json").read_text("utf-8"))
    except (OSError, ValueError, KeyError):
        raise NotFound(f"no realistic scene built for asset type '{kind}'") from None
    base = f"{SCENE_PREFIX}/{kind}/{version}"
    for layer in manifest["layers"]:
        layer["url"] = f"{base}/{layer['url']}"
    manifest.pop("generator", None)
    return manifest
