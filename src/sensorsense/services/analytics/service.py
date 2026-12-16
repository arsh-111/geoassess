"""Analytics use cases over one asset's data accessor: status, timeline, per-instrument
analyses, synthesis and behaviour.

Asset status is also persisted (assets service) so the tile view is fast after a restart.
Alerts, the model store API and the digital twin live in ``alerts``, ``model_admin`` and
``twin``; the shared runtime (loading, memoisation, store hooks) is ``runtime``.
"""

from __future__ import annotations

import hashlib
import json
import threading

import numpy as np
import pandas as pd

from ...analytics import changepoint, conformal, health, hysteresis, lag, quality, rca, tof
from ...analytics.accessor import AssetData
from ...contracts import schemas as s
from ...contracts.catalog import DRIVERS
from ...db import session_scope
from ..assets import service as assets
from ..common.errors import Invalid, NotFound
from . import ml
from . import repository as repo
from .runtime import (
    CUMULATIVE_KINDS,
    _call,
    _clean,
    _code,
    _dt,
    _flush_replays,
    _memo_once,
    _replayed,
    _run,
    _stamps,
    jsonable,
    load,
    log,
)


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


def time_of_failure(asset_id: str, code: str, at: str | None = None) -> s.TimeOfFailure:
    t = None
    if at is not None and str(at).strip():
        try:
            t = pd.Timestamp(str(at).strip())
        except (ValueError, TypeError) as exc:
            raise Invalid(f"at is not an ISO-8601 timestamp: {at!r}") from exc
    ad = load(asset_id)
    c = _code(ad, code, response_only=True)
    df = ad.get_series(c)
    values = pd.Series(df["value"].to_numpy(dtype=float), index=pd.DatetimeIndex(df["timestamp"]))
    return s.TimeOfFailure(sensor_code=c, **jsonable(tof.analyse(values, at=t)))


def _citations(query: str) -> list[dict]:
    try:
        from ...research.rag import get_kb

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
