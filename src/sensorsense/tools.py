"""Tool layer shared by the REST API, the MCP server and the agent.

Every tool validates its inputs, returns plain JSON-serialisable dicts, and is registered in
``TOOLS`` / ``TOOL_SPECS``. ``run_tool`` is the guarded dispatcher: only registered tools run,
and errors come back as data instead of exceptions.

The slower analyses (lag, hysteresis, forecast, RCA) are cached per process; results only
change when the data changes, and the data is loaded once per process.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any, Callable

import pandas as pd

from . import data
from .analytics import changepoint, conformal, health, hysteresis, lag, quality, rca
from .rag import get_kb

RECENT_DAYS = 7
DRIVERS = tuple(lag.SETTINGS)
CUMULATIVE_KINDS = {"inclinometer", "gnss"}


# --------------------------------------------------------------------------- validation
def _check(sensor_id: str, response_only: bool = False) -> str:
    sid = str(sensor_id).strip().upper()
    if sid not in data.SENSORS:
        raise ValueError(f"Unknown sensor '{sensor_id}'. Valid: "
                         f"{', '.join(data.list_sensor_ids())}")
    if response_only and data.spec(sid).role == "driver":
        raise ValueError(f"{sid} measures a driver (rain, reservoir or temperature); choose a "
                         f"response instrument such as PZ-03")
    return sid


def _check_choice(value: str, options: tuple[str, ...], name: str) -> str:
    v = str(value).strip().lower()
    if v not in options:
        raise ValueError(f"{name} must be one of {', '.join(options)}")
    return v


# --------------------------------------------------------------------------- inventory
def list_sensors() -> dict:
    return {"sensors": [data.sensor_meta(s) for s in data.list_sensor_ids()]}


def get_summary(sensor_id: str) -> dict:
    sid = _check(sensor_id)
    df = data.get_series(sid)
    week = df[df["timestamp"] > df["timestamp"].iloc[-1] - pd.Timedelta(days=RECENT_DAYS)]
    v = week["value"]
    return {**data.sensor_meta(sid), "latest": round(float(df["value"].iloc[-1]), 3),
            "last_timestamp": df["timestamp"].iloc[-1].isoformat(),
            "mean_7d": round(float(v.mean()), 3), "min_7d": round(float(v.min()), 3),
            "max_7d": round(float(v.max()), 3)}


def get_series(sensor_id: str, freq: str = "D", days: int = 730) -> dict:
    """Readings resampled for charts, plus the load-based expectation for response sensors."""
    sid = _check(sensor_id)
    freq = _check_choice(freq, ("h", "6h", "d"), "freq")
    freq = "D" if freq == "d" else freq
    s = data.as_series(sid, freq)
    s = s[s.index > s.index[-1] - pd.Timedelta(days=max(1, min(int(days), 730)))]
    out = {"sensor_id": sid, "unit": data.spec(sid).unit, "freq": freq,
           "timestamps": [t.isoformat() for t in s.index],
           "values": [None if pd.isna(v) else round(float(v), 3) for v in s]}
    if freq == "D" and data.spec(sid).role != "driver":
        expected = health.get_baseline(sid).frame["expected"].reindex(s.index)
        out["expected"] = [None if pd.isna(v) else round(float(v), 3) for v in expected]
    return out


# --------------------------------------------------------------------------- status
def health_check(sensor_id: str) -> dict:
    """OK / WATCH / ALERT judged on the driver-corrected residual, quality and alert levels."""
    return health.assess(_check(sensor_id))


def fleet_status() -> dict:
    rows = []
    for sid in data.list_sensor_ids():
        a = health.assess(sid)
        rows.append({"sensor_id": sid, "kind": data.spec(sid).kind, "status": a["status"],
                     "reasons": a["reasons"], "residual_z_30d": a.get("residual_z_30d")})
    counts = {s: sum(r["status"] == s for r in rows) for s in ("OK", "WATCH", "ALERT")}
    return {"counts": counts, "sensors": rows}


def check_data_quality(sensor_id: str, recent_days: int = 60) -> dict:
    return quality.check_quality(_check(sensor_id), max(1, min(int(recent_days), 730)))


# --------------------------------------------------------------------------- analytics
@lru_cache(maxsize=128)
def _lag_cached(sid: str, driver: str) -> dict:
    return lag.analyze_lag(sid, driver)


def analyze_lag(sensor_id: str, driver: str = "rainfall") -> dict:
    """Response lag behind a driver; accepted only when >= 3 of 4 methods agree."""
    sid = _check(sensor_id, response_only=True)
    return _lag_cached(sid, _check_choice(driver, DRIVERS, "driver"))


def detect_changepoints(sensor_id: str, on: str = "residual") -> dict:
    """PELT changepoints on the driver-corrected residual (default) or the raw daily series."""
    sid = _check(sensor_id)
    on = _check_choice(on, ("residual", "raw"), "on")
    if on == "residual":
        if data.spec(sid).role == "driver":
            raise ValueError("residual changepoints need a response instrument")
        fit = health.get_baseline(sid)
        result = changepoint.detect_changepoints(fit.frame["residual"], "level",
                                                 sigma=fit.residual_sigma, rho=fit.residual_rho)
    else:
        mode = "rate" if data.spec(sid).kind in CUMULATIVE_KINDS else "level"
        result = changepoint.detect_changepoints(data.as_series(sid, "D"), mode)
    return {"sensor_id": sid, "on": on, **result}


@lru_cache(maxsize=64)
def _hysteresis_cached(sid: str, load: str) -> dict:
    return hysteresis.analyze_hysteresis(sid, load)


def analyze_hysteresis(sensor_id: str, load: str = "reservoir",
                       include_loop: bool = False) -> dict:
    """Loop metrics of the response against reservoir level or air temperature."""
    sid = _check(sensor_id, response_only=True)
    res = dict(_hysteresis_cached(sid, _check_choice(load, tuple(hysteresis.LOAD_DRIVERS),
                                                     "load")))
    if not include_loop:
        res.pop("loop", None)
        res.pop("descriptions", None)
    return res


@lru_cache(maxsize=64)
def _forecast_cached(sid: str, horizon_hours: int) -> dict:
    return conformal.forecast_cqr(sid, horizon_hours)


def forecast(sensor_id: str, horizon_hours: int = 72) -> dict:
    """Forecast with conformal (CQR + adaptive) 90 % intervals, 6 to 72 hours ahead."""
    sid = _check(sensor_id, response_only=True)
    horizon = max(6, min(int(horizon_hours), 72))
    return _forecast_cached(sid, horizon)


@lru_cache(maxsize=64)
def _rca_cached(sid: str) -> dict:
    result = rca.analyze_root_cause(sid)
    result["runbook_citations"] = [
        {"source": c["source"], "heading": c["heading"], "text": c["text"][:400]}
        for c in get_kb().search(result.pop("runbook_query"), k=2)]
    return result


def root_cause_analysis(sensor_id: str) -> dict:
    """Ranked root-cause hypotheses with the evidence for and against each, and actions."""
    return _rca_cached(_check(sensor_id, response_only=True))


# --------------------------------------------------------------------------- knowledge
def search_knowledge(query: str, k: int = 3) -> dict:
    return {"query": query, "results": get_kb().search(query, k=max(1, min(int(k), 5)))}


def research(question: str) -> dict:
    """Agentic RAG (LangGraph + Qdrant): grounded, cited answer, or an explicit abstention."""
    if not question or len(question.strip()) < 3:
        raise ValueError("question must be at least 3 characters")
    from .research.graph import run  # lazy: keeps import time low for non-RAG callers

    res = run(question.strip()[:500])
    res.pop("contexts", None)
    return res


# --------------------------------------------------------------------------- registry
TOOLS: dict[str, Callable[..., dict]] = {
    "list_sensors": list_sensors, "get_summary": get_summary, "health_check": health_check,
    "fleet_status": fleet_status, "check_data_quality": check_data_quality,
    "analyze_lag": analyze_lag, "detect_changepoints": detect_changepoints,
    "analyze_hysteresis": analyze_hysteresis, "forecast": forecast,
    "root_cause_analysis": root_cause_analysis, "search_knowledge": search_knowledge,
    "research": research,
}

_SID = {"sensor_id": {"type": "string", "description": "Instrument ID such as PZ-03"}}


def _spec(description: str, properties: dict | None = None, required: list | None = None
          ) -> dict[str, Any]:
    return {"description": description,
            "schema": {"type": "object", "properties": properties or {},
                       "required": required or []}}


TOOL_SPECS: dict[str, dict[str, Any]] = {
    "list_sensors": _spec("List all instruments with type, unit, zone and location."),
    "get_summary": _spec("Latest value and 7-day statistics for an instrument.", _SID,
                         ["sensor_id"]),
    "health_check": _spec("OK/WATCH/ALERT status from the driver-corrected residual, data "
                          "quality and design alert levels, with reasons.", _SID, ["sensor_id"]),
    "fleet_status": _spec("Status of every instrument on the dam at once."),
    "check_data_quality": _spec("Instrument/telemetry checks: gaps, stuck values, spikes, "
                                "steps, out-of-range.", _SID, ["sensor_id"]),
    "analyze_lag": _spec("How many hours an instrument lags rainfall, reservoir level or "
                         "temperature (CCF, DTW, Granger, LightGBM; accepted only if they "
                         "agree).", {**_SID, "driver": {"type": "string",
                                                         "enum": list(DRIVERS)}},
                         ["sensor_id"]),
    "detect_changepoints": _spec("When behaviour changed (PELT, BIC penalty), on the "
                                 "driver-corrected residual or the raw series.",
                                 {**_SID, "on": {"type": "string",
                                                 "enum": ["residual", "raw"]}}, ["sensor_id"]),
    "analyze_hysteresis": _spec("Hysteresis loop metrics (energy, stiffness, damping, "
                                "reversals, backbone) against reservoir or temperature cycles.",
                                {**_SID, "load": {"type": "string",
                                                  "enum": list(hysteresis.LOAD_DRIVERS)}},
                                ["sensor_id"]),
    "forecast": _spec("Forecast 6-72 h ahead with calibrated 90 % conformal intervals.",
                      {**_SID, "horizon_hours": {"type": "integer"}}, ["sensor_id"]),
    "root_cause_analysis": _spec("Root cause analysis: ranked hypotheses (structural, "
                                 "instrument, telemetry, environmental) with evidence for and "
                                 "against, recommended actions and runbook citations.", _SID,
                                 ["sensor_id"]),
    "research": _spec("Answer an engineering question from the runbooks with citations "
                      "(agentic RAG; abstains when evidence is missing).",
                      {"question": {"type": "string"}}, ["question"]),
    "search_knowledge": _spec("Search the engineering runbooks and sensor guides.",
                              {"query": {"type": "string"}, "k": {"type": "integer"}},
                              ["query"]),
}


def run_tool(name: str, args: dict | None = None) -> dict:
    """Guarded dispatcher: only registered tools run, and errors come back as data."""
    if name not in TOOLS:
        return {"error": f"Unknown tool '{name}'"}
    try:
        return TOOLS[name](**(args or {}))
    except (ValueError, TypeError, KeyError) as exc:
        return {"error": str(exc)}
