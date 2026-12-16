"""Tool layer shared by the MCP server and the agent (the REST API uses the same services).

Every tool is asset-aware (``asset_id`` + instrument code), validates its inputs, returns plain
JSON-serialisable dicts, and is registered in ``TOOLS`` / ``TOOL_SPECS``. ``run_tool`` is the
guarded dispatcher: only registered tools run, and errors come back as data, not exceptions.

The analyses are cached per (asset, data version) by the services, so repeated calls are cheap
and any new reading or instrument invalidates them.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pandas as pd

from ..contracts.catalog import DRIVERS
from ..services.analytics import alerts, twin
from ..services.analytics import service as analytics
from ..services.assets import service as assets
from ..services.common import auth
from ..services.common.errors import DomainError
from ..services.sensors import service as sensors

RECENT_DAYS = 7


def _dump(model) -> dict:
    return model.model_dump(mode="json")


def _ad(asset_id: str):
    return sensors.load_asset_data(str(asset_id).strip().lower())


def _code(asset_id: str, sensor_id: str, response_only: bool = False) -> str:
    ad = _ad(asset_id)
    code = str(sensor_id).strip().upper()
    if not ad.has(code):
        raise ValueError(f"Unknown sensor '{sensor_id}' on asset '{asset_id}'. Valid: "
                         f"{', '.join(ad.list_codes())}")
    if response_only and ad.spec(code).role == "driver":
        example = next(iter(ad.list_codes(include_drivers=False)), "a response instrument")
        raise ValueError(f"{code} measures a driver ({', '.join(ad.drivers)}); choose a "
                         f"response instrument such as {example}")
    return code


def _choice(value: str, options: tuple[str, ...], name: str) -> str:
    v = str(value).strip().lower()
    if v not in options:
        raise ValueError(f"{name} must be one of {', '.join(options)}")
    return v


# --------------------------------------------------------------------------- inventory
def list_assets() -> dict:
    page = assets.list_assets()
    return {"assets": [{"asset_id": a.id, "name": a.name, "type": a.type,
                        "overall_status": a.overall_status, "sensor_count": a.sensor_count}
                       for a in page.items]}


def list_sensors(asset_id: str) -> dict:
    return {"asset_id": asset_id,
            "sensors": [{k: v for k, v in _dump(x).items() if k not in ("asset_id",)}
                        for x in sensors.list_sensors(asset_id)]}


def get_summary(asset_id: str, sensor_id: str) -> dict:
    code = _code(asset_id, sensor_id)
    ad = _ad(asset_id)
    df = ad.get_series(code)
    sp = ad.spec(code)
    meta = {"asset_id": asset_id, "sensor_id": code, "kind": sp.kind, "unit": sp.unit,
            "role": sp.role, "zone": sp.zone, "drivers": list(sp.drivers)}
    if df.empty:
        return {**meta, "latest": None}
    week = df[df["timestamp"] > df["timestamp"].iloc[-1] - pd.Timedelta(days=RECENT_DAYS)]
    v = week["value"]
    return {**meta, "latest": round(float(df["value"].iloc[-1]), 3),
            "last_timestamp": df["timestamp"].iloc[-1].isoformat(),
            "mean_7d": round(float(v.mean()), 3), "min_7d": round(float(v.min()), 3),
            "max_7d": round(float(v.max()), 3)}


# --------------------------------------------------------------------------- status
def health_check(asset_id: str, sensor_id: str) -> dict:
    """OK / WATCH / ALERT judged on the driver-corrected residual, quality and alert levels."""
    return _dump(analytics.health_of(asset_id, _code(asset_id, sensor_id)))


def asset_status(asset_id: str) -> dict:
    return _dump(analytics.asset_status(asset_id))


def check_data_quality(asset_id: str, sensor_id: str, recent_days: int = 60) -> dict:
    return _dump(analytics.quality_of(asset_id, _code(asset_id, sensor_id),
                                      max(1, min(int(recent_days), 730))))


# --------------------------------------------------------------------------- analytics
def analyze_lag(asset_id: str, sensor_id: str, driver: str = "rainfall") -> dict:
    """Response lag behind a driver; accepted only when >= 3 of 4 methods agree."""
    code = _code(asset_id, sensor_id, response_only=True)
    return _dump(analytics.lag_of(asset_id, code, _choice(driver, DRIVERS, "driver")))


def detect_changepoints(asset_id: str, sensor_id: str, on: str = "residual") -> dict:
    on = _choice(on, ("residual", "raw"), "on")
    code = _code(asset_id, sensor_id, response_only=on == "residual")
    return _dump(analytics.changepoints_of(asset_id, code, on))


def analyze_hysteresis(asset_id: str, sensor_id: str, load: str = "water_level",
                       include_loop: bool = False) -> dict:
    code = _code(asset_id, sensor_id, response_only=True)
    return _dump(analytics.hysteresis_of(asset_id, code, _choice(load, DRIVERS, "load"),
                                         bool(include_loop)))


def forecast(asset_id: str, sensor_id: str, horizon_hours: int = 72) -> dict:
    code = _code(asset_id, sensor_id, response_only=True)
    return _dump(analytics.forecast_of(asset_id, code, max(6, min(int(horizon_hours), 72))))


def root_cause_analysis(asset_id: str, sensor_id: str) -> dict:
    """Ranked root-cause hypotheses with the evidence for and against each, and actions."""
    code = _code(asset_id, sensor_id, response_only=True)
    return _dump(analytics.root_cause(asset_id, code))


def analysis_synthesis(asset_id: str, sensor_id: str) -> dict:
    """Do lag, hysteresis and forecast tell a consistent story? Checks + overall confidence."""
    code = _code(asset_id, sensor_id, response_only=True)
    r = _dump(analytics.synthesis_of(asset_id, code))
    return {k: r.get(k) for k in ("code", "confidence", "summary", "checks")} | {
        "lags": {d: {"lag_hours": x.get("lag_hours"), "accepted": x.get("accepted"),
                      "confidence": x.get("confidence")} for d, x in r["lag"].items()}}


def alert_history(asset_id: str, since: str | None = None, until: str | None = None) -> dict:
    """Alert episodes over time (health, quality, behaviour, MSPC, self-check)."""
    r = _dump(alerts.alert_timeline(str(asset_id).strip().lower(), since, until))
    r["episodes"] = r["episodes"][-30:]           # keep the 30 most recent episodes
    return r


def behaviour_assessment(asset_id: str, window_days: int = 14) -> dict:
    """Asset-wide behaviour: early warnings, cluster transitions, data-level corrections,
    and the health of the behaviour model itself (compact summary)."""
    r = _dump(analytics.behaviour_of(str(asset_id).strip().lower(), int(window_days)))
    return {"asset_id": r["asset_id"], "method": r["method"],
            "window_days": r["window_days"], "warnings": r["warnings"],
            "transitions": r["transitions"], "corrections": r["corrections"],
            "clusters": r["clusters"], "model_health": r["model_health"],
            "mspc_variables": r["mspc"]["variables"]}


# --------------------------------------------------------------------------- digital twin (v0.7)
def tarp_status(asset_id: str, sensor_id: str) -> dict:
    """Design signal: TARP level, envelope position and recent crossings (independent of the
    statistical health status)."""
    from ..services.escalation import service as escalation

    r = _dump(escalation.tarp_status(str(asset_id).strip().lower(), _code(asset_id, sensor_id)))
    r["crossings"] = r["crossings"][-10:]
    return r


def zone_states(asset_id: str) -> dict:
    """Per zone: worst status, highest TARP level, largest residual departure, early warnings."""
    return _dump(twin.zone_summary(str(asset_id).strip().lower()))


def what_if(asset_id: str, sensor_id: str, driver: str, change: float, mode: str = "offset",
            days: int = 30, ramp: bool = True) -> dict:
    """Predicted response of an instrument if a driver changes (from the day after the last
    reading), with a 90 % conformal interval and the TARP level per day."""
    from ..contracts import schemas as s

    body = s.WhatIfRequest(adjustments=[s.DriverAdjustment(
        driver=_choice(driver, DRIVERS, "driver"), mode=_choice(mode, ("offset", "scale", "set"),
                                                               "mode"),
        value=float(change), ramp=bool(ramp))], days=max(1, min(int(days), 365)))
    r = _dump(twin.what_if(str(asset_id).strip().lower(),
                                _code(asset_id, sensor_id, response_only=True), body))
    pts = r.pop("points")
    step = max(1, len(pts) // 10)                  # a compact trajectory for the model
    r["trajectory"] = pts[::step] + ([pts[-1]] if (len(pts) - 1) % step else [])
    r["final"] = pts[-1]
    r.pop("drivers", None)
    return r


def insar_points(asset_id: str) -> dict:
    """Satellite InSAR layer near the asset: count, velocity range and the fastest-moving
    points with their nearest instrument (compare before concluding)."""
    from ..services.insar import service as insar

    aid = str(asset_id).strip().lower()
    layer = insar.get_layer(aid)
    pts = sorted(layer.points, key=lambda p: abs(p.mean_velocity), reverse=True)
    top = []
    for p in pts[:5]:
        near = insar.get_point(aid, p.pid).nearest_instruments[:1]
        top.append({"pid": p.pid, "mean_velocity_mm_per_year": p.mean_velocity,
                    "coherence": p.coherence, "east_m": round(p.position.east, 1),
                    "north_m": round(p.position.north, 1),
                    "nearest_instrument": _dump(near[0]) if near else None})
    v = [p.mean_velocity for p in layer.points]
    return {"asset_id": aid, "product": layer.product, "source": layer.source_ref,
            "points": len(v), "velocity_min": min(v, default=None),
            "velocity_max": max(v, default=None), "fastest": top,
            "note": "InSAR velocity is along the product's measured direction (line of sight, "
                    "vertical or east-west); it is not an instrument reading."}


def time_of_failure(asset_id: str, sensor_id: str, at: str | None = None) -> dict:
    """Inverse-velocity time-of-failure prediction per fit window, with its caveats (always
    report the caveats and the spread between windows with the numbers)."""
    r = _dump(analytics.time_of_failure(str(asset_id).strip().lower(), sensor_id, at))
    r.pop("series", None)
    for w in r["windows"]:
        w.pop("fit_line", None)
    return r


def status_report(asset_id: str) -> dict:
    """Report narrative built from the analyses (deterministic; every number traceable)."""
    from ..services.reports import service as reports

    return _dump(reports.get_narrative(str(asset_id).strip().lower()))


def field_report(asset_id: str) -> dict:
    """Status and audit summary: both signals per instrument, open escalations, field-verified
    alerts and their confirmed causes."""
    r = _dump(twin.field_report(str(asset_id).strip().lower()))
    r["verifications"] = r["verifications"][-30:]
    return r


# --------------------------------------------------------------------------- knowledge
def search_knowledge(query: str, k: int = 3) -> dict:
    from ..research.rag import get_kb

    return {"query": query, "results": get_kb().search(query, k=max(1, min(int(k), 5)))}


def research(question: str) -> dict:
    """Agentic RAG (LangGraph + Qdrant): grounded, cited answer, or an explicit abstention."""
    if not question or len(question.strip()) < 3:
        raise ValueError("question must be at least 3 characters")
    from ..research.graph import run  # lazy: keeps import time low for non-RAG callers

    res = run(question.strip()[:500])
    res.pop("contexts", None)
    return res


# --------------------------------------------------------------------------- registry
TOOLS: dict[str, Callable[..., dict]] = {
    "list_assets": list_assets, "list_sensors": list_sensors, "get_summary": get_summary,
    "health_check": health_check, "asset_status": asset_status,
    "fleet_status": asset_status,          # backwards-compatible name
    "check_data_quality": check_data_quality, "analyze_lag": analyze_lag,
    "detect_changepoints": detect_changepoints, "analyze_hysteresis": analyze_hysteresis,
    "forecast": forecast, "root_cause_analysis": root_cause_analysis,
    "analysis_synthesis": analysis_synthesis, "alert_history": alert_history,
    "behaviour_assessment": behaviour_assessment,
    "tarp_status": tarp_status, "zone_states": zone_states, "what_if": what_if,
    "insar_points": insar_points,
    "time_of_failure": time_of_failure,
    "status_report": status_report,
    "field_report": field_report,
    "search_knowledge": search_knowledge, "research": research,
}

_AID = {"asset_id": {"type": "string",
                     "description": "Asset slug such as demo-dam (see list_assets)"}}
_SID = {**_AID, "sensor_id": {"type": "string",
                              "description": "Instrument code such as PZ-03"}}
_AS = ["asset_id", "sensor_id"]


def _spec(description: str, properties: dict | None = None, required: list | None = None
          ) -> dict[str, Any]:
    return {"description": description,
            "schema": {"type": "object", "properties": properties or {},
                       "required": required or []}}


TOOL_SPECS: dict[str, dict[str, Any]] = {
    "list_assets": _spec("List monitored assets (dam, mine, lake, metro station, airport) "
                         "with their overall status."),
    "list_sensors": _spec("List the instruments of an asset with kind, unit, zone, drivers, "
                          "status and latest value.", _AID, ["asset_id"]),
    "get_summary": _spec("Latest value and 7-day statistics for an instrument.", _SID, _AS),
    "health_check": _spec("OK/WATCH/ALERT status from the driver-corrected residual, data "
                          "quality and design alert levels, with reasons.", _SID, _AS),
    "asset_status": _spec("Status of every instrument on an asset at once.", _AID,
                          ["asset_id"]),
    "check_data_quality": _spec("Instrument/telemetry checks: gaps, stuck values, spikes, "
                                "steps, out-of-range.", _SID, _AS),
    "analyze_lag": _spec("How many hours an instrument lags a driver (rainfall, water_level, "
                         "temperature, excavation, traffic) - CCF, DTW, Granger, LightGBM; "
                         "accepted only if they agree.",
                         {**_SID, "driver": {"type": "string", "enum": list(DRIVERS)}}, _AS),
    "detect_changepoints": _spec("When behaviour changed (PELT, BIC penalty), on the "
                                 "driver-corrected residual or the raw series.",
                                 {**_SID, "on": {"type": "string",
                                                 "enum": ["residual", "raw"]}}, _AS),
    "analyze_hysteresis": _spec("Hysteresis loop metrics (energy, stiffness, damping, "
                                "reversals, backbone) against a cyclic load driver.",
                                {**_SID, "load": {"type": "string", "enum": list(DRIVERS)}},
                                _AS),
    "forecast": _spec("Forecast 6-72 h ahead with calibrated 90 % conformal intervals.",
                      {**_SID, "horizon_hours": {"type": "integer"}}, _AS),
    "root_cause_analysis": _spec("Root cause analysis: ranked hypotheses (structural, "
                                 "instrument, telemetry, environmental) for the asset type, "
                                 "with evidence for and against, recommended actions and "
                                 "runbook citations.", _SID, _AS),
    "analysis_synthesis": _spec("Cross-check lag, hysteresis and forecast of an instrument: "
                                "consistency checks and an overall confidence.", _SID, _AS),
    "alert_history": _spec("Alert episodes of an asset over time (start/end, level, "
                           "reasons, acknowledgements) plus known incident markers.",
                           {**_AID, "since": {"type": "string",
                                              "description": "ISO-8601 start (optional)"},
                            "until": {"type": "string",
                                      "description": "ISO-8601 end (optional)"}},
                           ["asset_id"]),
    "behaviour_assessment": _spec("Asset-wide behavioural early warning: MSPC, sensor "
                                  "cluster transitions, zone-correlated warnings, data-level "
                                  "self-corrections and model health.",
                                  {**_AID, "window_days": {"type": "integer"}},
                                  ["asset_id"]),
    "tarp_status": _spec("Design signal of an instrument: TARP level (Green/Amber/Red...), "
                         "position in its design envelope and recent level crossings.",
                         _SID, _AS),
    "zone_states": _spec("Zone-level state of an asset: worst status, highest TARP level, "
                         "largest residual departure and adaptive early-warning alarms.",
                         _AID, ["asset_id"]),
    "what_if": _spec("What-if scenario: predicted response of an instrument if a driver "
                     "changes (e.g. water_level +3 m over 30 days), with a 90 % conformal "
                     "interval, TARP level and caveats.",
                     {**_SID, "driver": {"type": "string", "enum": list(DRIVERS)},
                      "change": {"type": "number",
                                 "description": "offset in driver units, scale factor, or "
                                                "the value to set"},
                      "mode": {"type": "string", "enum": ["offset", "scale", "set"]},
                      "days": {"type": "integer"}, "ramp": {"type": "boolean"}},
                     [*_AS, "driver", "change"]),
    "insar_points": _spec("Satellite InSAR points (EGMS) near an asset: velocity range and the "
                          "fastest-moving points with their nearest instrument.",
                          _AID, ["asset_id"]),
    "time_of_failure": _spec("Inverse-velocity (Fukuzono) time-of-failure prediction of an "
                             "accelerating instrument for 7/14/30-day fit windows, with "
                             "caveats; 'at' gives a hindcast as of a past date.",
                             {**_SID, "at": {"type": "string",
                                             "description": "ISO date (optional)"}}, _AS),
    "status_report": _spec("Status report narrative of an asset (summary, zones by "
                           "criticality, escalations, field verification), built from the "
                           "analyses; rephrase it but keep every number.", _AID, ["asset_id"]),
    "field_report": _spec("Exportable status and audit summary of an asset: both signals per "
                          "instrument, open escalations and field-verified alerts.",
                          _AID, ["asset_id"]),
    "research": _spec("Answer an engineering question from the runbooks with citations "
                      "(agentic RAG; abstains when evidence is missing).",
                      {"question": {"type": "string"}}, ["question"]),
    "search_knowledge": _spec("Search the engineering runbooks and sensor guides.",
                              {"query": {"type": "string"}, "k": {"type": "integer"}},
                              ["query"]),
}
assert set(TOOL_SPECS) == set(TOOLS) - {"fleet_status"}


def run_tool(name: str, args: dict | None = None) -> dict:
    """Guarded dispatcher: only registered tools run, and errors come back as data."""
    if name not in TOOLS:
        return {"error": f"Unknown tool '{name}'"}
    try:
        aid = (args or {}).get("asset_id")
        if aid is not None and not auth.visible(aid):    # tenancy: same answer as unknown
            return {"error": f"asset '{aid}' not found"}
        return TOOLS[name](**(args or {}))
    except DomainError as exc:
        return {"error": exc.detail}
    except (ValueError, TypeError, KeyError) as exc:
        return {"error": str(exc).strip("'\"")}
