"""Analytics use cases over one asset's data accessor.

Results are memoised on the ``AssetData`` instance, which the sensors service keeps per
(asset, data version): any write to the asset's sensors or readings invalidates them. Asset
status is also persisted (assets service) so the tile view is fast after a restart.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

import numpy as np
import pandas as pd

from ...analytics import changepoint, conformal, health, hysteresis, lag, quality, rca
from ...analytics.accessor import AssetData
from ...contracts import schemas as s
from ...contracts.catalog import DRIVERS
from ..assets import service as assets
from ..common.errors import Invalid, NotFound
from ..sensors import service as sensors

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
    return sensors.load_asset_data(asset_id)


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
        a = health.assess(ad, code)
        z = a.get("residual_z_30d")
        return {"code": code, "kind": ad.spec(code).kind, "status": a["status"],
                "reasons": list(a["reasons"]),
                "residual_z_30d": None if z is None or not np.isfinite(z) else float(z)}
    except Exception as exc:  # one bad instrument must not break the asset view
        log.exception("health of %s/%s failed", ad.asset_id, code)
        return {"code": code, "kind": ad.spec(code).kind, "status": "UNKNOWN",
                "reasons": [f"analysis failed: {type(exc).__name__}"], "residual_z_30d": None}


def compute_status(ad: AssetData) -> dict[str, dict]:
    return ad.memo("status", lambda: {c: _row(ad, c) for c in ad.list_codes()})


def status_by_code(asset_id: str) -> dict[str, dict]:
    version, cached = assets.cached_status(asset_id)
    if cached is not None:
        return cached
    ad = load(asset_id)
    rows = compute_status(ad)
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
    fits = {c: health.try_baseline(ad, c) for c in ad.list_codes(include_drivers=False)}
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
    fit = health.try_baseline(ad, code)
    return None if fit is None else fit.frame["expected"]


# --------------------------------------------------------------------------- per sensor
def health_of(asset_id: str, code: str) -> s.Health:
    ad = load(asset_id)
    c = _code(ad, code)
    a = jsonable(dict(health.assess(ad, c)))
    a.pop("sensor_id", None)
    return s.Health(**a)


def quality_of(asset_id: str, code: str, days: int = 60) -> s.QualityReport:
    if not 1 <= int(days) <= 3650:
        raise Invalid("days must be between 1 and 3650")
    ad = load(asset_id)
    c = _code(ad, code)
    q = jsonable(dict(quality.check_quality(ad, c, int(days))))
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
        r = dict(_run(rca.analyze_root_cause, ad, c))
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
    r = jsonable(dict(_run(lag.analyze_lag, ad, c, driver)))
    r.pop("sensor_id", None)
    return s.LagResult(**r)


def changepoints_of(asset_id: str, code: str, on: str = "residual") -> s.Changepoints:
    if on not in ("residual", "raw"):
        raise Invalid("on must be 'residual' or 'raw'")
    ad = load(asset_id)
    c = _code(ad, code, response_only=(on == "residual"))

    def build() -> dict:
        if on == "residual":
            fit = _run(health.get_baseline, ad, c)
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
    r = dict(_run(hysteresis.analyze_hysteresis, ad, c, load_))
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
    r = jsonable(dict(_run(conformal.forecast_cqr, ad, c, horizon)))
    r.pop("sensor_id", None)
    r["origin"] = _dt(r["origin"])
    r["points"] = [s.ForecastPoint(**{**p, "timestamp": _dt(p["timestamp"])})
                   for p in r["points"]]
    return s.Forecast(**r)
