"""Sensors + readings use cases, and the per-asset data accessor used by the analytics.

``load_asset_data(asset_id)`` returns an ``analytics.accessor.AssetData`` for the asset's
current data version, cached in memory; every write here bumps the version (via the assets
service), which invalidates the accessor and every analysis memoised on it.
"""

from __future__ import annotations

import dataclasses
import inspect
import threading
import zlib
from collections import OrderedDict
from datetime import UTC, datetime

import numpy as np
import pandas as pd

from ...analytics.accessor import (
    DRIVER_KINDS,
    AssetData,
    SensorInfo,
    TruthEvent,
    clean_frame,
    frame_from_arrays,
)
from ...contracts import schemas as s
from ...contracts.catalog import ASSET_TYPE_INFO, SENSOR_KINDS
from ...contracts.domain import SensorDefinition
from ...db import session_scope
from ...db.models import Sensor
from ...modelstore import attach as attach_store
from ..assets import service as assets
from ..assets import templates
from ..common.errors import Conflict, Invalid, NotFound
from . import raw_repository as raw_repo
from . import raw_service
from . import repository as repo

CACHE_SIZE = 8
_cache: OrderedDict[str, AssetData] = OrderedDict()
_cache_lock = threading.Lock()
_load_locks: dict[str, threading.Lock] = {}


# --------------------------------------------------------------------------- conversions
def to_seconds(ts) -> np.ndarray:
    """Timestamps (pandas/py datetimes, naive = UTC) -> int64 UNIX seconds."""
    idx = pd.DatetimeIndex(pd.to_datetime(ts, utc=True))
    return (idx.tz_convert("UTC").tz_localize(None).values.astype("datetime64[s]")
            .astype(np.int64))


def _utc(t) -> datetime:
    t = pd.Timestamp(t)
    t = t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")
    return t.to_pydatetime()


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _info(row: Sensor) -> SensorInfo:
    return SensorInfo(code=row.code, kind=row.kind, unit=row.unit, role=row.role,
                      description=row.description, position=(row.east, row.north, row.up),
                      zone=row.zone, host_element=row.host_element,
                      drivers=tuple(row.drivers or ()), alert_level=row.alert_level,
                      limits=tuple(row.limits) if row.limits else None)


_TRUTH_FIELDS = {f.name for f in dataclasses.fields(TruthEvent)}


def _truth(row) -> TruthEvent:
    """Ground-truth event row -> analytics TruthEvent (UTC-naive timestamps like the data);
    sensor_onsets is passed when the analytics' TruthEvent has that field."""
    def naive(t) -> pd.Timestamp:
        t = pd.Timestamp(t)
        return t.tz_convert("UTC").tz_localize(None) if t.tzinfo else t

    kw = {"event_id": row.event_id, "category": row.category, "start": naive(row.start),
          "description": row.description, "expected_cause": dict(row.expected or {})}
    if "sensor_onsets" in _TRUTH_FIELDS:
        kw["sensor_onsets"] = {k: naive(v) for k, v in (row.sensor_onsets or {}).items()}
    return TruthEvent(**kw)


# --------------------------------------------------------------------------- accessor cache
def load_asset_data(asset_id: str) -> AssetData:
    with _cache_lock:
        lock = _load_locks.setdefault(asset_id, threading.Lock())
    with lock, session_scope() as session:
        asset = assets.get_or_404(session, asset_id)
        version = asset.data_version
        with _cache_lock:
            cached = _cache.get(asset_id)
            if cached is not None and cached.version == version:
                _cache.move_to_end(asset_id)
                return cached
        rows = repo.list_sensors(session, asset_id)
        data = repo.load(session, [r.id for r in rows])
        # v0.8: readings flagged invalid in the field stay stored but are left out here
        from ..field.service import flagged_ts

        for sid, bad in flagged_ts(session, [r.id for r in rows]).items():
            ts, vals = data[sid]
            keep = ~np.isin(ts, np.fromiter(bad, np.int64, len(bad)))
            data[sid] = (ts[keep], vals[keep])
        raw_frames = {r.code: frame_from_arrays(*data[r.id]) for r in rows}
        # analytics see the *reduced* series (identity for plain scalar instruments)
        state = raw_service.reduce_asset(session, asset_id, rows, raw_frames, version)
        frames = {c: red.frame for c, red in state["reduced"].items()}
        events = [_truth(e) for e in assets.repo.events(session, asset_id)]
        kw = {}
        if _ACCESSOR_TAKES_CHANGES:
            kw["known_changes"] = state["known_changes"]
            kw["reduction_meta"] = {c: red.meta() for c, red in state["reduced"].items()
                                    if not red.plain}
        ad = AssetData(asset_id, asset.type, [_info(r) for r in rows], frames, version,
                       events=events, **kw)
        attach_store(ad)        # fitted models are loaded from / saved to the model store
    with _cache_lock:
        _cache[asset_id] = ad
        _cache.move_to_end(asset_id)
        while len(_cache) > CACHE_SIZE:
            _cache.popitem(last=False)
    return ad


# driver instruments that are compensation inputs, not loads (no ``DRIVER_KINDS`` entry)
_AUX_DRIVERS = {"barometer": "barometric_pressure"}
_ACCESSOR_TAKES_CHANGES = "known_changes" in inspect.signature(AssetData.__init__).parameters


def forget(asset_id: str) -> None:
    with _cache_lock:
        _cache.pop(asset_id, None)
    raw_service.forget(asset_id)


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()
    raw_service.forget()


# --------------------------------------------------------------------------- inventory
def counts_by_asset() -> dict[str, int]:
    with session_scope() as session:
        return repo.counts_by_asset(session)


def inventory(asset_id: str) -> dict:
    with session_scope() as session:
        rows = repo.list_sensors(session, asset_id)
        start, end = repo.time_range(session, asset_id)
    drivers: dict[str, str] = {}
    for r in rows:
        d = DRIVER_KINDS.get(r.kind)
        if r.role == "driver" and d and d not in drivers:
            drivers[d] = r.code
    return {"count": len(rows), "drivers": drivers, "start": start, "end": end}


def persist_generated(session, asset_id: str, defs: list[SensorDefinition],
                      readings: dict[str, pd.DataFrame]) -> int:
    """Store a template's instruments and readings inside the caller's transaction."""
    rows = [Sensor(asset_id=asset_id, code=d.code, kind=d.kind, unit=d.unit, role=d.role,
                   description=d.description, east=float(d.position[0]),
                   north=float(d.position[1]), up=float(d.position[2]), zone=d.zone or "",
                   host_element=d.host_element, drivers=list(d.drivers),
                   alert_level=d.alert_level, limits=list(d.limits) if d.limits else None,
                   data_source="simulated")
            for d in defs]
    repo.add_all(session, rows)
    n = 0
    for row in rows:
        df = readings.get(row.code)
        if df is None or len(df) == 0:
            continue
        df = clean_frame(df)
        n += repo.bulk_insert(session, row.id, to_seconds(df["timestamp"]),
                              df["value"].to_numpy())
    return n


# --------------------------------------------------------------------------- views
def _status_of(asset_id: str, codes: list[str]) -> dict[str, str]:
    from ..analytics import service as analytics  # lazy: analytics depends on sensors

    try:
        return analytics.status_for(asset_id, codes)
    except NotFound:
        raise
    except Exception:
        return {c: "UNKNOWN" for c in codes}


def _to_schema(row: Sensor, status: str, latest: tuple[int, float] | None) -> s.Sensor:
    return s.Sensor(code=row.code, asset_id=row.asset_id, kind=row.kind, unit=row.unit,
                    role=row.role, description=row.description,
                    position=s.LocalPosition(east=row.east, north=row.north, up=row.up),
                    zone=row.zone, host_element=row.host_element,
                    drivers=list(row.drivers or []), alert_level=row.alert_level,
                    data_source=row.data_source, status=status,
                    latest_value=None if latest is None else round(latest[1], 6),
                    latest_timestamp=None if latest is None else
                    datetime.fromtimestamp(latest[0], UTC),
                    created_at=_aware(row.created_at),
                    data_type=raw_service.data_type(row.kind))


def _latest(asset_id: str, rows: list[Sensor], session) -> dict[int, tuple[int, float]]:
    """Latest stored value per scalar sensor; latest *reduced* value for raw-unit and
    profile instruments (their raw rows are not engineering values)."""
    latest = repo.latest(session, [r.id for r in rows
                                   if raw_service.data_type(r.kind) == "scalar"])
    return latest


def _latest_reduced(asset_id: str, rows: list[Sensor], latest: dict) -> dict:
    other = [r for r in rows if raw_service.data_type(r.kind) != "scalar"]
    for r in other:
        try:
            v = raw_service.latest_reduced(asset_id, r.code)
        except Exception:
            v = None
        if v is not None:
            latest[r.id] = v
    return latest


def _get_or_404(session, asset_id: str, code: str) -> Sensor:
    assets.get_or_404(session, asset_id)
    row = repo.get(session, asset_id, code.upper())
    if row is None:
        raise NotFound(f"sensor '{code}' not found on asset '{asset_id}'")
    return row


def list_sensors(asset_id: str) -> list[s.Sensor]:
    with session_scope() as session:
        assets.get_or_404(session, asset_id)
        rows = repo.list_sensors(session, asset_id)
        latest = _latest(asset_id, rows, session)
    latest = _latest_reduced(asset_id, rows, latest)
    status = _status_of(asset_id, [r.code for r in rows])
    return [_to_schema(r, status.get(r.code, "UNKNOWN"), latest.get(r.id)) for r in rows]


def get_sensor(asset_id: str, code: str) -> s.Sensor:
    with session_scope() as session:
        row = _get_or_404(session, asset_id, code)
        latest = _latest(asset_id, [row], session)
    latest = _latest_reduced(asset_id, [row], latest).get(row.id)
    return _to_schema(row, _status_of(asset_id, [row.code]).get(row.code, "UNKNOWN"), latest)


def sensor_meta(asset_id: str, code: str) -> SensorInfo:
    with session_scope() as session:
        return _info(_get_or_404(session, asset_id, code))


# --------------------------------------------------------------------------- writes
def _next_code(existing: set[str], prefix: str) -> str:
    nums = [int(c.split("-")[1]) for c in existing
            if c.split("-")[0] == prefix and c.split("-")[1].isdigit()]
    n = max(nums, default=0) + 1
    if n > 999:
        raise Conflict(f"no free code left for prefix {prefix}")
    return f"{prefix}-{n:02d}"


def _validate_drivers(asset_type: str, drivers: list[str]) -> list[str]:
    allowed = ASSET_TYPE_INFO[asset_type]["drivers"]
    bad = [d for d in drivers if d not in allowed]
    if bad:
        raise Invalid(f"driver(s) {', '.join(bad)} are not measured on a {asset_type} asset "
                      f"(available: {', '.join(allowed)})")
    return list(dict.fromkeys(drivers))


def create_sensor(asset_id: str, body: s.SensorCreate) -> s.Sensor:
    kind = SENSOR_KINDS.get(body.kind)
    if kind is None:
        raise Invalid(f"unknown sensor kind '{body.kind}' (see /api/v1/sensor-kinds)")
    role = kind["role"]
    with session_scope() as session:
        asset = assets.get_or_404(session, asset_id)
        atype, aseed = asset.type, asset.seed or 0
        existing_rows = repo.list_sensors(session, asset_id)
    existing = {r.code for r in existing_rows}
    code = body.code or _next_code(existing, kind["prefix"])
    if code in existing:
        raise Conflict(f"sensor code '{code}' already exists on asset '{asset_id}'")
    if role == "driver":
        drv = DRIVER_KINDS.get(body.kind) or _AUX_DRIVERS.get(body.kind, body.kind)
        # auxiliary drivers (barometer) are compensation inputs on any asset type
        if body.kind not in _AUX_DRIVERS and drv not in ASSET_TYPE_INFO[atype]["drivers"]:
            raise Invalid(f"a {atype} asset does not use the {drv} driver")
        taken = [r.code for r in existing_rows if r.role == "driver" and r.kind == body.kind]
        if taken:
            raise Conflict(f"asset '{asset_id}' already measures {drv} with {taken[0]}")
        if body.data_source == "simulated":
            raise Invalid("driver instruments cannot be simulated; use data_source='manual' "
                          "and POST their readings")
        drivers: list[str] = []
    elif body.drivers is None:
        allowed = ASSET_TYPE_INFO[atype]["drivers"]
        drivers = [d for d in kind["default_drivers"] if d in allowed]
    else:
        drivers = _validate_drivers(atype, body.drivers)

    definition = SensorDefinition(
        code=code, kind=body.kind, unit=kind["unit"], role=role,
        description=body.description or f"{kind['label']} {code}",
        position=(body.position.east, body.position.north, body.position.up),
        zone=body.zone, host_element=body.host_element, drivers=tuple(drivers),
        alert_level=body.alert_level)
    history: pd.DataFrame | None = None
    if body.data_source == "simulated":
        ad = load_asset_data(asset_id)
        frame = ad.driver_frame("h")
        if frame.empty:
            raise Invalid(f"asset '{asset_id}' has no driver data to simulate from; add "
                          f"driver instruments and readings first, or use data_source='manual'")
        usable = [d for d in drivers if d in frame.columns]
        if not usable:
            raise Invalid(f"none of the drivers {drivers} is measured on asset '{asset_id}'")
        frame = frame.interpolate(limit_direction="both")
        seed = (aseed * 1_000_003 + zlib.crc32(code.encode())) % (2**31 - 1)
        history = templates.get_template(atype).simulate_sensor(frame, definition, seed)

    with session_scope() as session:
        if repo.get(session, asset_id, code) is not None:
            raise Conflict(f"sensor code '{code}' already exists on asset '{asset_id}'")
        row = Sensor(asset_id=asset_id, code=code, kind=body.kind, unit=kind["unit"],
                     role=role, description=definition.description,
                     east=body.position.east, north=body.position.north,
                     up=body.position.up, zone=body.zone, host_element=body.host_element,
                     drivers=drivers, alert_level=body.alert_level,
                     data_source=body.data_source)
        repo.add(session, row)
        if history is not None and len(history):
            df = clean_frame(history)
            repo.bulk_insert(session, row.id, to_seconds(df["timestamp"]),
                             df["value"].to_numpy())
        assets.bump_version(session, asset_id)
    return get_sensor(asset_id, code)


def update_sensor(asset_id: str, code: str, body: s.SensorUpdate) -> s.Sensor:
    fields = body.model_fields_set
    with session_scope() as session:
        row = _get_or_404(session, asset_id, code)
        atype = assets.get_or_404(session, asset_id).type
        if "description" in fields and body.description is not None:
            row.description = body.description
        if "position" in fields and body.position is not None:
            row.east, row.north, row.up = body.position.east, body.position.north, \
                body.position.up
        if "zone" in fields and body.zone is not None:
            row.zone = body.zone
        if "host_element" in fields:
            row.host_element = body.host_element
        if "drivers" in fields and body.drivers is not None:
            if row.role == "driver" and body.drivers:
                raise Invalid("driver instruments do not respond to other drivers")
            row.drivers = _validate_drivers(atype, body.drivers)
        if "alert_level" in fields and body.alert_level != row.alert_level:
            from ..audit import service as audit

            audit.record(session, action="sensor.alert_level", entity_type="sensor",
                         entity_id=row.code, asset_id=asset_id,
                         before={"alert_level": row.alert_level},
                         after={"alert_level": body.alert_level})
            row.alert_level = body.alert_level
        assets.bump_version(session, asset_id)
        code = row.code
    return get_sensor(asset_id, code)


def delete_sensor(asset_id: str, code: str) -> None:
    with session_scope() as session:
        row = _get_or_404(session, asset_id, code)
        if row.kind in _AUX_DRIVERS:
            users = raw_service.barometer_users(session, asset_id)
            if users:
                raise Conflict(f"{row.code} is the barometer that compensates the unvented "
                               f"vibrating-wire gauge(s) {', '.join(users)}; delete them or "
                               f"their certificates' zero_barometric_kpa first")
        elif row.role == "driver":
            drv = DRIVER_KINDS.get(row.kind)
            dependants = [r.code for r in repo.list_sensors(session, asset_id)
                          if r.role != "driver" and drv in (r.drivers or [])]
            if dependants:
                raise Conflict(f"{row.code} measures the {drv} driver that "
                               f"{len(dependants)} instrument(s) depend on "
                               f"({', '.join(dependants)}); remove {drv} from their drivers "
                               f"or delete them first")
        raw_repo.delete_for_sensor(session, row.id)
        repo.delete_sensor(session, row)
        assets.bump_version(session, asset_id)
        deleted = row.code
    from ...modelstore import registry as model_registry

    model_registry.on_sensor_deleted(asset_id, deleted)


# --------------------------------------------------------------------------- readings
def _parse_time(value: str | None, name: str) -> pd.Timestamp | None:
    if value is None or value == "":
        return None
    try:
        t = pd.Timestamp(value)
    except (ValueError, TypeError) as exc:
        raise Invalid(f"{name} is not an ISO-8601 timestamp: {value!r}") from exc
    return t.tz_convert("UTC").tz_localize(None) if t.tzinfo else t


def get_readings(asset_id: str, code: str, freq: str = "D", start: str | None = None,
                 end: str | None = None, layer: str = "reduced") -> s.Series:
    """Resampled readings. ``layer=raw``: stored values (digits for vibrating-wire gauges);
    ``layer=reduced``: engineering values. Both carry provenance and a gap mask; bins inside a
    gap longer than ``max_gap`` are None, never interpolated."""
    if layer not in ("raw", "reduced"):
        raise Invalid("layer must be 'raw' or 'reduced'")
    t0, t1 = _parse_time(start, "start"), _parse_time(end, "end")
    if t0 is not None and t1 is not None and t1 < t0:
        raise Invalid("end must not be before start")
    info = sensor_meta(asset_id, code)
    return raw_service.get_readings(asset_id, info, freq, t0, t1, layer)


def ingest_readings(asset_id: str, code: str, batch: s.ReadingBatch) -> s.IngestResult:
    frame = pd.DataFrame({"timestamp": [_utc(r.timestamp) for r in batch.readings],
                          "value": [float(r.value) for r in batch.readings]})
    if not np.isfinite(frame["value"]).all():
        raise Invalid("reading values must be finite numbers")
    ts = to_seconds(frame["timestamp"])
    frame = pd.DataFrame({"ts": ts, "value": frame["value"]}).drop_duplicates("ts", keep="last")
    with session_scope() as session:
        row = _get_or_404(session, asset_id, code)
        if raw_service.data_type(row.kind) != "scalar":
            raise Invalid(f"{row.code} is a {row.kind} instrument: POST raw units to "
                          f".../readings/raw or surveys to .../readings/profile")
        inserted, updated = repo.upsert(session, row.id, frame["ts"].to_numpy(),
                                        frame["value"].to_numpy())
        assets.bump_version(session, asset_id)
    from ..escalation import engine as escalation

    escalation.process_live_safe(asset_id)       # TARP crossings in the new data
    return s.IngestResult(inserted=inserted, updated=updated)
