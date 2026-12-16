"""Analytics use cases over one asset's data accessor.

Results are memoised on the ``AssetData`` instance, which the sensors service keeps per
(asset, data version): any write to the asset's sensors or readings invalidates them. Asset
status is also persisted (assets service) so the tile view is fast after a restart.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from datetime import UTC, datetime, timedelta

import numpy as np
import pandas as pd

from ...analytics import changepoint, conformal, health, hysteresis, lag, quality, rca
from ...analytics.accessor import AssetData
from ...contracts import schemas as s
from ...contracts.catalog import DRIVERS
from ...db import session_scope
from ...modelstore import KINDS as MODEL_KINDS
from ...modelstore import ModelStore
from ...modelstore import attach as attach_store
from ...modelstore import jobs as model_jobs
from ...modelstore import registry as model_registry
from ...modelstore import store as model_store_mod
from ..assets import service as assets
from ..audit import service as audit
from ..common.errors import Invalid, NotFound, Unavailable
from ..sensors import service as sensors
from . import ml, replay_cache
from . import repository as repo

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


# --------------------------------------------------------------------------- status
def _row(ad: AssetData, code: str) -> dict:
    try:
        a = _call(health.assess, ad, code)
        z = a.get("residual_z_30d")
        return {"code": code, "kind": ad.spec(code).kind, "status": a["status"],
                "reasons": list(a["reasons"]),
                "residual_z_30d": None if z is None or not np.isfinite(z) else float(z),
                "early_warning": bool((a.get("early_warning") or {}).get("alarm"))}
    except Exception as exc:  # one bad instrument must not break the asset view
        log.exception("health of %s/%s failed", ad.asset_id, code)
        return {"code": code, "kind": ad.spec(code).kind, "status": "UNKNOWN",
                "reasons": [f"analysis failed: {type(exc).__name__}"], "residual_z_30d": None}


def compute_status(ad: AssetData) -> dict[str, dict]:
    return ad.memo("status", lambda: {c: _row(ad, c) for c in ad.list_codes()})


_status_locks: dict[str, threading.Lock] = {}
_status_locks_guard = threading.Lock()


def status_by_code(asset_id: str) -> dict[str, dict]:
    version, cached = assets.cached_status(asset_id)
    if cached is not None:
        return cached
    # single-flight per asset: concurrent first requests (e.g. the gallery and the seeding
    # warm-up) wait for one computation instead of each fitting and storing every baseline
    with _status_locks_guard:
        lock = _status_locks.setdefault(asset_id, threading.Lock())
    with lock:
        version, cached = assets.cached_status(asset_id)
        if cached is not None:
            return cached
        ad = load(asset_id)
        rows = compute_status(ad)
        _flush_replays(ad)
        assets.save_status(asset_id, ad.version, rows)
        return rows


def status_for(asset_id: str, codes: list[str]) -> dict[str, str]:
    """Status of some instruments: from the persisted cache, else computed (one-by-one when
    only one is asked for, so a single-sensor view does not analyse the whole asset)."""
    _, cached = assets.cached_status(asset_id)
    if cached is None and len(codes) > 1:
        cached = status_by_code(asset_id)
    if cached is not None:
        return {c: cached.get(c, {}).get("status", "UNKNOWN") for c in codes}
    ad = load(asset_id)
    return {c: _row(ad, c)["status"] if ad.has(c) else "UNKNOWN" for c in codes}


def asset_status(asset_id: str) -> s.AssetStatus:
    rows = status_by_code(asset_id)
    counts = {"OK": 0, "WATCH": 0, "ALERT": 0, "UNKNOWN": 0}
    for r in rows.values():
        counts[r["status"]] += 1
    return s.AssetStatus(asset_id=asset_id, counts=s.StatusCounts(**counts),
                         sensors=[s.SensorStatusRow(**r) for r in
                                  sorted(rows.values(), key=lambda r: r["code"])])


# --------------------------------------------------------------------------- timeline
def timeline(asset_id: str) -> s.Timeline:
    ad = load(asset_id)
    return ad.memo("timeline", lambda: _timeline(ad))


def _timeline(ad: AssetData) -> s.Timeline:
    drivers = ad.driver_frame("D")
    fits = {c: _call(health.try_baseline, ad, c)
            for c in ad.list_codes(include_drivers=False)}
    index = drivers.index if not drivers.empty else pd.DatetimeIndex([])
    for fit in fits.values():
        if fit is not None:
            index = index.union(fit.frame.index)
    if not len(index):
        start, end = ad.data_range()
        if start is not None:
            index = pd.date_range(start.normalize(), end.normalize(), freq="D")
    drv = {d: _clean(drivers[d].reindex(index), 3) for d in ad.drivers} if len(index) else {}
    residual = {c: (_clean(fit.residual_z().reindex(index), 2) if fit is not None
                    else [None] * len(index)) for c, fit in fits.items()}
    return s.Timeline(timestamps=_stamps(index), drivers=drv, residual_z=residual)


def expected_series(asset_id: str, code: str) -> pd.Series | None:
    ad = load(asset_id)
    fit = _call(health.try_baseline, ad, code)
    return None if fit is None else fit.frame["expected"]


# --------------------------------------------------------------------------- per sensor
def health_of(asset_id: str, code: str) -> s.Health:
    ad = load(asset_id)
    c = _code(ad, code)
    a = jsonable(dict(_call(health.assess, ad, c)))
    a.pop("sensor_id", None)
    # two independent signals, never merged (tarp-escalation skill): the statistical one is
    # the residual / changepoint status, the design one the TARP level and envelope position
    a["statistical_signal"] = a.get("status")
    a["design_signal"] = _design_signal(ad, c)
    return s.Health(**a)


def _design_signal(ad: AssetData, code: str) -> s.TarpStatus | None:
    from ..escalation import design
    from ..escalation import service as escalation

    try:
        return escalation.design_signal(ad, code,
                                        max_crossings=design.MAX_CROSSINGS_IN_HEALTH)
    except NotFound:
        raise
    except Exception:  # the design signal must not break the statistical one
        log.exception("design signal of %s/%s failed", ad.asset_id, code)
        return None


def quality_of(asset_id: str, code: str, days: int = 60) -> s.QualityReport:
    if not 1 <= int(days) <= 3650:
        raise Invalid("days must be between 1 and 3650")
    ad = load(asset_id)
    c = _code(ad, code)
    q = jsonable(dict(_call(quality.check_quality, ad, c, int(days))))
    q.pop("sensor_id", None)
    return s.QualityReport(**q)


def _citations(query: str) -> list[dict]:
    try:
        from ...rag import get_kb

        return [{"source": c["source"], "heading": c["heading"], "text": c["text"][:400]}
                for c in get_kb().search(query, k=2)]
    except Exception:  # knowledge base is optional for the analysis itself
        log.exception("runbook search failed")
        return []


def root_cause(asset_id: str, code: str) -> s.RootCause:
    ad = load(asset_id)
    c = _code(ad, code, response_only=True)

    def build() -> dict:
        r = dict(_run(_call, rca.analyze_root_cause, ad, c))
        r["runbook_citations"] = _citations(r.pop("runbook_query"))
        r.pop("sensor_id", None)
        return jsonable(r)

    r = dict(ad.memo(("rca_api", c), build))
    if r.get("onset"):
        r["onset"] = _dt(r["onset"])
    return s.RootCause(**r)


def lag_of(asset_id: str, code: str, driver: str = "rainfall") -> s.LagResult:
    if driver not in DRIVERS:
        raise Invalid(f"driver must be one of {', '.join(DRIVERS)}")
    ad = load(asset_id)
    c = _code(ad, code, response_only=True)
    r = jsonable(dict(_run(_call, lag.analyze_lag, ad, c, driver)))
    r.pop("sensor_id", None)
    return s.LagResult(**r)


def changepoints_of(asset_id: str, code: str, on: str = "residual") -> s.Changepoints:
    if on not in ("residual", "raw"):
        raise Invalid("on must be 'residual' or 'raw'")
    ad = load(asset_id)
    c = _code(ad, code, response_only=(on == "residual"))

    def build() -> dict:
        if on == "residual":
            fit = _run(_call, health.get_baseline, ad, c)
            return changepoint.detect_changepoints(fit.frame["residual"], "level",
                                                   sigma=fit.residual_sigma,
                                                   rho=fit.residual_rho)
        mode = "rate" if ad.spec(c).kind in CUMULATIVE_KINDS else "level"
        return changepoint.detect_changepoints(ad.as_series(c, "D"), mode)

    r = jsonable(dict(ad.memo(("changepoints", c, on), build)))
    r["changepoints"] = [_dt(t) for t in r["changepoints"]]
    return s.Changepoints(code=c, on=on, **r)


def hysteresis_of(asset_id: str, code: str, load_: str = "water_level",
                  include_loop: bool = False) -> s.HysteresisResult:
    if load_ not in DRIVERS:
        raise Invalid(f"load must be one of {', '.join(DRIVERS)}")
    ad = load(asset_id)
    c = _code(ad, code, response_only=True)
    r = dict(_run(_call, hysteresis.analyze_hysteresis, ad, c, load_))
    r.pop("sensor_id", None)
    loop = r.pop("loop", None)
    if not include_loop:
        r.pop("cycles", None)
        r.pop("descriptions", None)
    r = jsonable(r)
    if include_loop and loop is not None:
        r["loop"] = s.HysteresisLoop(load=loop["load"], response=loop["response"],
                                     timestamps=[_dt(t) for t in loop["timestamps"]])
    r.setdefault("descriptions", {})
    return s.HysteresisResult(**r)


def forecast_of(asset_id: str, code: str, horizon_hours: int = 72) -> s.Forecast:
    if not 1 <= int(horizon_hours) <= 720:
        raise Invalid("horizon_hours must be between 1 and 720 (forecasts go up to 72 h)")
    horizon = max(6, min(int(horizon_hours), 72))
    ad = load(asset_id)
    c = _code(ad, code, response_only=True)
    fn = getattr(conformal, "forecast", None) or conformal.forecast_cqr   # round-2 entry point
    r = jsonable(dict(ad.memo(("forecast_api", c, horizon),
                              lambda: _run(_call, fn, ad, c, horizon))))
    r.pop("sensor_id", None)
    r["origin"] = _dt(r["origin"])
    r["points"] = [s.ForecastPoint(**{**p, "timestamp": _dt(p["timestamp"])})
                   for p in r["points"]]
    return s.Forecast(**r)


# =========================================================================== round 2 (v0.4)
# Synthesis, alert history and behaviour come from ml-engineer's entry points (see ml.py); a
# missing entry point is a 503 problem. Results are memoised on the AssetData of the current
# data version, so every write to the asset's sensors/readings invalidates them;
# acknowledgements are merged at response time.
ALERT_FIELDS = set(s.AlertEpisode.model_fields)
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


# --------------------------------------------------------------------------- synthesis
def synthesis_of(asset_id: str, code: str) -> s.AnalysisSynthesis:
    ad = load(asset_id)
    c = _code(ad, code, response_only=True)

    def build() -> dict:
        fn = ml.require("synthesis", "synthesize")
        r = jsonable(dict(ml.as_dict(_run(_call, fn, ad, c))))
        r.pop("sensor_id", None)
        return r

    return s.AnalysisSynthesis.model_validate(_memo_once(ad, ("synthesis", c), build))


# --------------------------------------------------------------------------- behaviour
def asset_verdicts(asset_id: str) -> dict[str, str]:
    """alert_id -> analyst verdict (confirmed | false_alarm | known_cause) stored for the asset."""
    with session_scope() as session:
        return repo.verdicts(session, asset_id)


def verdicts_hash(verdicts: dict[str, str]) -> str:
    """Short stable hash of a verdict mapping (part of the behaviour cache key)."""
    blob = json.dumps(sorted(verdicts.items()), separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:12]


def behaviour_of(asset_id: str, window_days: int = 14) -> s.BehaviourAssessment:
    if not 7 <= int(window_days) <= 90:
        raise Invalid("window_days must be between 7 and 90")
    w = int(window_days)
    ad = load(asset_id)

    # Analyst verdicts feed the track record. They are not data writes (no version bump), so a
    # hash of them is part of the cache key, but only when ``assess`` accepts them. The entry
    # point itself is resolved inside build, so a persisted result is still served when it is
    # unavailable; without stored verdicts the key does not depend on the signature at all.
    key: tuple = ("behaviour", w)
    kwargs: dict = {"window_days": w}
    verdicts = asset_verdicts(asset_id)
    if verdicts:
        probe = ml.entry("behaviour", "assess")
        if probe is not None and ml.accepts(probe, "verdicts"):
            kwargs["verdicts"] = verdicts
            key = (*key, "v" + verdicts_hash(verdicts))
    else:
        kwargs["verdicts"] = {}          # dropped by ml.call when assess does not take it

    def build() -> dict:
        fn = ml.require("behaviour", "assess")
        return jsonable(dict(ml.as_dict(_run(_replayed, fn, ad, **kwargs))))

    result = _memo_once(ad, key, build, persist=True)
    return s.BehaviourAssessment.model_validate(result)


# --------------------------------------------------------------------------- alerts
def _episodes(ad: AssetData) -> list[dict]:
    def build() -> list[dict]:
        fn = ml.require("alerts", "alert_history")
        r = ml.as_dict(_run(_replayed, fn, ad, since=None, until=None))
        if isinstance(r, dict):
            r = r.get("episodes", [])
        out = []
        for e in r or []:
            e = jsonable({k: v for k, v in ml.as_dict(e).items() if k in ALERT_FIELDS})
            for k in ("acknowledged", "acknowledged_by", "acknowledged_at",
                      "acknowledgement_note", "verdict", "verdict_by", "verdict_at",
                      "field_cause", "inspected_at"):
                e.pop(k, None)
            out.append(s.AlertEpisode.model_validate(e).model_dump())
        return sorted(out, key=lambda e: (e["start"], e["id"]))

    return _memo_once(ad, ("alerts",), build, persist=True)


def _with_acks(asset_id: str, episodes: list[dict]) -> list[s.AlertEpisode]:
    with session_scope() as session:
        acks = {k: (a.acknowledged_by, a.acknowledged_at, a.note, a.verdict, a.verdict_by,
                    a.verdict_at, a.field_cause, a.inspected_at)
                for k, a in repo.acks(session, asset_id).items()}
    out = []
    for e in episodes:
        a = acks.get(e["id"])
        if a is not None:
            e = {**e, "acknowledged": True, "acknowledged_by": a[0],
                 "acknowledged_at": _dt(a[1]), "acknowledgement_note": a[2] or None,
                 "verdict": a[3], "verdict_by": a[4],
                 "verdict_at": _dt(a[5]) if a[5] is not None else None,
                 "field_cause": a[6], "inspected_at": _dt(a[7]) if a[7] is not None else None}
        out.append(s.AlertEpisode(**e))
    return out


def _markers(asset_id: str) -> list[s.EventMarker]:
    out = []
    for e in assets.ground_truth(asset_id):
        codes = sorted(set(e["expected"]) | set(e.get("sensor_onsets") or {}))
        out.append(s.EventMarker(event_id=e["event_id"], category=e["category"],
                                 start=e["start"], description=e["description"],
                                 sensors=codes))
    return sorted(out, key=lambda m: m.start)


def alert_timeline(asset_id: str, since: str | None = None,
                   until: str | None = None) -> s.AlertTimeline:
    t0, t1 = _parse_time(since, "since"), _parse_time(until, "until")
    if t0 is not None and t1 is not None and t1 < t0:
        raise Invalid("until must not be before since")
    ad = load(asset_id)
    episodes = _episodes(ad)
    if t0 is not None:
        episodes = [e for e in episodes if e["end"] is None or _dt(e["end"]) >= t0]
    if t1 is not None:
        episodes = [e for e in episodes if _dt(e["start"]) <= t1]
    start, end = ad.data_range()
    now = datetime.now(UTC)
    w0 = t0 or (_dt(start) if start is not None else now)
    w1 = t1 or (_dt(end) if end is not None else now)
    markers = [m for m in _markers(asset_id) if w0 <= _dt(m.start) <= w1]
    return s.AlertTimeline(asset_id=asset_id, start=w0, end=w1,
                           episodes=_with_acks(asset_id, episodes), events=markers)


def acknowledge_alert(asset_id: str, alert_id: str, body: s.AlertAck) -> s.AlertEpisode:
    ad = load(asset_id)
    episode = next((e for e in _episodes(ad) if e["id"] == alert_id), None)
    if episode is None:
        raise NotFound(f"alert '{alert_id}' not found on asset '{asset_id}'")
    with session_scope() as session:
        assets.get_or_404(session, asset_id)
        prev = repo.acks(session, asset_id).get(alert_id)
        before = None if prev is None else _ack_state(prev)
        # an omitted verdict keeps the stored one; an explicit value (or null) replaces it and
        # records verdict_by/verdict_at. A verdict on an already-acknowledged episode keeps the
        # acknowledgement's name, time and note (the body's note is appended, see repo).
        verdict = body.verdict if "verdict" in body.model_fields_set else repo.KEEP
        now = datetime.now(UTC)
        # field verification: an omitted field_cause keeps the stored one (like verdict)
        field = repo.KEEP
        if "field_cause" in body.model_fields_set:
            field = (body.field_cause,
                     None if body.field_cause is None else (body.inspected_at or now))
        row = repo.upsert_ack(session, asset_id, alert_id, body.acknowledged_by.strip(),
                              now, body.note, verdict, field)
        after = _ack_state(row)
        actor = body.acknowledged_by.strip()
        if prev is None or (verdict is repo.KEEP and field is repo.KEEP):
            audit.record(session, action="alert.ack", entity_type="alert", entity_id=alert_id,
                         asset_id=asset_id, actor=actor, before=before, after=after,
                         note=body.note or "")
        if verdict is not repo.KEEP:
            audit.record(session, action="alert.verdict", entity_type="alert",
                         entity_id=alert_id, asset_id=asset_id, actor=actor, before=before,
                         after=after, note=body.note or "")
        if field is not repo.KEEP:
            audit.record(session, action="alert.field_verification", entity_type="alert",
                         entity_id=alert_id, asset_id=asset_id, actor=actor, before=before,
                         after=after, note=body.note or "")
    return _with_acks(asset_id, [episode])[0]


def _ack_state(row) -> dict:
    return {"acknowledged_by": row.acknowledged_by, "acknowledged_at": row.acknowledged_at,
            "note": row.note, "verdict": row.verdict, "verdict_by": row.verdict_by,
            "verdict_at": row.verdict_at, "field_cause": row.field_cause,
            "inspected_at": row.inspected_at}


# --------------------------------------------------------------------------- self-alerting
def evaluate_asset(asset_id: str, window_days: int = 14) -> dict:
    """Re-evaluate one asset (status, behaviour, alert history) and warm the caches.
    Used by the gateway's background evaluator. Returns a short summary."""
    rows = status_by_code(asset_id)
    ad = load(asset_id)
    warnings: list[str] = []
    try:
        warnings = [w.id for w in behaviour_of(asset_id, window_days).warnings]
    except (Invalid, Unavailable):
        log.warning("behaviour of %s unavailable during evaluation", asset_id)
    episodes = _episodes(ad)
    active = [e["id"] for e in episodes if e["end"] is None and e["level"] == "ALERT"]
    return {"asset_id": asset_id, "version": ad.version,
            "alert_sensors": sorted(c for c, r in rows.items() if r["status"] == "ALERT"),
            "active_alert_episodes": active, "warnings": warnings}


# =========================================================================== model store API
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


model_jobs.set_runner(refit_models)
model_store_mod.set_on_due(_queue_due_refit)


# --------------------------------------------------------------------------- digital twin (v0.7)
_STATUS_RANK = {"OK": 0, "UNKNOWN": 1, "WATCH": 2, "ALERT": 3}


def what_if(asset_id: str, code: str, body: s.WhatIfRequest) -> s.WhatIfResult:
    """Predicted response of one instrument under adjusted drivers (analytics.whatif)."""
    from ...analytics import tarp, whatif
    from ..escalation import service as escalation

    ad = load(asset_id)
    c = _code(ad, code, response_only=True)
    plan = escalation.plan_of(asset_id, c)
    start = None
    if body.start is not None:
        start = pd.Timestamp(body.start)
        start = start.tz_convert("UTC").tz_localize(None) if start.tzinfo else start
    r = _run(whatif.simulate, ad, c, [a.model_dump() for a in body.adjustments], body.days,
             start, plan, tarp.evaluate_tarp)
    return s.WhatIfResult(**jsonable(r))


def zone_summary(asset_id: str) -> s.ZoneSummary:
    """Per zone: worst statistical status, highest TARP level, largest residual departure and
    the instruments with an adaptive early-warning alarm (response instruments only)."""
    rows = status_by_code(asset_id)
    ad = load(asset_id)
    groups: dict[str, list[str]] = {}
    for c in ad.list_codes(include_drivers=False):
        groups.setdefault(ad.spec(c).zone or "unzoned", []).append(c)
    zones = []
    for zone, codes in sorted(groups.items()):
        pos = np.array([ad.spec(c).position for c in codes], dtype=float)
        statuses = [rows.get(c, {}).get("status", "UNKNOWN") for c in codes]
        zs = [abs(z) for c in codes
              if (z := rows.get(c, {}).get("residual_z_30d")) is not None]
        design = [d for c in codes if (d := _design_signal(ad, c)) is not None
                  and d.rank is not None]
        top = max(design, key=lambda d: d.rank, default=None)
        zones.append(s.ZoneState(
            zone=zone, sensor_codes=codes,
            centroid=s.LocalPosition(east=float(pos[:, 0].mean()),
                                     north=float(pos[:, 1].mean()), up=float(pos[:, 2].mean())),
            statistical_signal=max(statuses, key=_STATUS_RANK.__getitem__),
            design_level=None if top is None else top.level,
            design_rank=None if top is None else top.rank,
            max_abs_z=round(max(zs), 2) if zs else None,
            early_warning=[c for c in codes if rows.get(c, {}).get("early_warning")]))
    return s.ZoneSummary(asset_id=asset_id, zones=zones)


def field_report(asset_id: str) -> s.FieldReport:
    """Exportable status and audit summary (both signals, open escalations, verifications)."""
    from ..escalation import service as escalation

    rows = status_by_code(asset_id)
    ad = load(asset_id)
    with session_scope() as session:
        a = assets.get_or_404(session, asset_id)
        name, origin, ref = a.name, a.data_origin or "synthetic", a.source_ref or ""
    sensors_out = []
    for c in ad.list_codes():
        sp = ad.spec(c)
        d = _design_signal(ad, c) if sp.role != "driver" else None
        sensors_out.append(s.FieldReportSensor(
            code=c, zone=sp.zone, role=sp.role,
            statistical_signal=rows.get(c, {}).get("status", "UNKNOWN"),
            design_level=None if d is None else d.level,
            design_rank=None if d is None else d.rank,
            early_warning=bool(rows.get(c, {}).get("early_warning"))))
    open_esc = [e for e in escalation.list_escalations(asset_id) if e.status != "closed"]
    verifications, counts = [], {}
    for e in _with_acks(asset_id, _episodes(ad)):
        if not e.acknowledged:
            continue
        verifications.append(s.FieldVerification(
            alert_id=e.id, sensor_code=e.sensor_code, source=e.source, level=e.level,
            start=e.start, title=e.title, verdict=e.verdict, field_cause=e.field_cause,
            inspected_at=e.inspected_at, acknowledged_by=e.acknowledged_by,
            note=e.acknowledgement_note or ""))
        if e.field_cause:
            counts[e.field_cause] = counts.get(e.field_cause, 0) + 1
    return s.FieldReport(asset_id=asset_id, asset_name=name, generated_at=datetime.now(UTC),
                         data_origin=origin, source_ref=ref, sensors=sensors_out,
                         open_escalations=open_esc, verifications=verifications,
                         cause_counts=counts,
                         audit_events=audit.list_events(asset_id, limit=1).total)
