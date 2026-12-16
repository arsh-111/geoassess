"""MCP server exposing the SensorSense analytics to any MCP client (Claude Desktop, Claude Code).

Run (stdio):  python -m sensorsense.assistant.mcp_server
Requires:     pip install -r requirements-extras.txt

Tools are asset-aware: call ``list_assets`` first, then pass ``asset_id`` (e.g. demo-dam) and an
instrument code. Each MCP tool is a thin wrapper over ``tools.run_tool``, so the MCP surface, the
REST API and the built-in agent share one implementation, validation and error format.
The database is the one the gateway uses (``DATABASE_URL``).
"""

from __future__ import annotations

from mcp.server.fastmcp import FastMCP

from . import tools

mcp = FastMCP("sensorsense")


@mcp.tool()
def list_assets() -> dict:
    """List monitored assets (dam, mine, lake, metro station, airport) with overall status."""
    return tools.run_tool("list_assets")


@mcp.tool()
def list_sensors(asset_id: str) -> dict:
    """List the instruments of an asset with kind, unit, zone, drivers, status, latest value."""
    return tools.run_tool("list_sensors", {"asset_id": asset_id})


@mcp.tool()
def asset_status(asset_id: str) -> dict:
    """OK/WATCH/ALERT status of every instrument on an asset."""
    return tools.run_tool("asset_status", {"asset_id": asset_id})


@mcp.tool()
def health_check(asset_id: str, sensor_id: str) -> dict:
    """Status of one instrument from its driver-corrected residual, data quality and alert
    level, with reasons."""
    return tools.run_tool("health_check", {"asset_id": asset_id, "sensor_id": sensor_id})


@mcp.tool()
def root_cause_analysis(asset_id: str, sensor_id: str) -> dict:
    """Ranked root-cause hypotheses (for the asset type) with evidence, actions and runbook
    citations."""
    return tools.run_tool("root_cause_analysis", {"asset_id": asset_id, "sensor_id": sensor_id})


@mcp.tool()
def analyze_lag(asset_id: str, sensor_id: str, driver: str = "rainfall") -> dict:
    """Response lag (hours) behind a driver: rainfall, water_level, temperature, excavation or
    traffic. CCF, DTW, Granger and LightGBM must agree (>= 3 of 4) for it to be accepted."""
    return tools.run_tool("analyze_lag", {"asset_id": asset_id, "sensor_id": sensor_id,
                                          "driver": driver})


@mcp.tool()
def detect_changepoints(asset_id: str, sensor_id: str, on: str = "residual") -> dict:
    """PELT changepoints on the driver-corrected 'residual' (default) or the 'raw' series."""
    return tools.run_tool("detect_changepoints", {"asset_id": asset_id, "sensor_id": sensor_id,
                                                  "on": on})


@mcp.tool()
def analyze_hysteresis(asset_id: str, sensor_id: str, load: str = "water_level") -> dict:
    """Hysteresis loop metrics against a cyclic load driver (water_level, temperature, ...)."""
    return tools.run_tool("analyze_hysteresis", {"asset_id": asset_id, "sensor_id": sensor_id,
                                                 "load": load})


@mcp.tool()
def forecast(asset_id: str, sensor_id: str, horizon_hours: int = 72) -> dict:
    """Forecast 6-72 h ahead with calibrated 90 % conformal (CQR) intervals."""
    return tools.run_tool("forecast", {"asset_id": asset_id, "sensor_id": sensor_id,
                                       "horizon_hours": horizon_hours})


@mcp.tool()
def check_data_quality(asset_id: str, sensor_id: str) -> dict:
    """Gaps, stuck values, spikes, steps and out-of-range readings in the last 60 days."""
    return tools.run_tool("check_data_quality", {"asset_id": asset_id, "sensor_id": sensor_id})


@mcp.tool()
def analysis_synthesis(asset_id: str, sensor_id: str) -> dict:
    """Consistency of lag, hysteresis and forecast for an instrument, with confidence."""
    return tools.run_tool("analysis_synthesis", {"asset_id": asset_id, "sensor_id": sensor_id})


@mcp.tool()
def alert_history(asset_id: str, since: str | None = None, until: str | None = None) -> dict:
    """Alert episodes of an asset over time, with acknowledgements and incident markers."""
    return tools.run_tool("alert_history", {"asset_id": asset_id, "since": since,
                                             "until": until})


@mcp.tool()
def behaviour_assessment(asset_id: str, window_days: int = 14) -> dict:
    """Asset-wide behavioural early warnings, transitions, corrections and model health."""
    return tools.run_tool("behaviour_assessment", {"asset_id": asset_id,
                                                    "window_days": window_days})


@mcp.tool()
def tarp_status(asset_id: str, sensor_id: str) -> dict:
    """Design signal: TARP level, envelope position and recent crossings of an instrument."""
    return tools.run_tool("tarp_status", {"asset_id": asset_id, "sensor_id": sensor_id})


@mcp.tool()
def zone_states(asset_id: str) -> dict:
    """Per zone: worst status, highest TARP level, largest departure, early-warning alarms."""
    return tools.run_tool("zone_states", {"asset_id": asset_id})


@mcp.tool()
def time_of_failure(asset_id: str, sensor_id: str, at: str | None = None) -> dict:
    """Inverse-velocity time-of-failure per fit window, with caveats (at = hindcast date)."""
    args = {"asset_id": asset_id, "sensor_id": sensor_id}
    return tools.run_tool("time_of_failure", args | ({"at": at} if at else {}))


@mcp.tool()
def status_report(asset_id: str) -> dict:
    """Status report narrative built from the analyses (every number traceable)."""
    return tools.run_tool("status_report", {"asset_id": asset_id})


@mcp.tool()
def insar_points(asset_id: str) -> dict:
    """Satellite InSAR points near an asset: velocity range, fastest points, nearest instrument."""
    return tools.run_tool("insar_points", {"asset_id": asset_id})


@mcp.tool()
def what_if(asset_id: str, sensor_id: str, driver: str, change: float, mode: str = "offset",
            days: int = 30, ramp: bool = True) -> dict:
    """Predicted response if a driver changes (offset / scale / set), with a 90 % conformal
    interval, TARP level and caveats."""
    return tools.run_tool("what_if", {"asset_id": asset_id, "sensor_id": sensor_id,
                                      "driver": driver, "change": change, "mode": mode,
                                      "days": days, "ramp": ramp})


@mcp.tool()
def field_report(asset_id: str) -> dict:
    """Status and audit summary: both signals, open escalations, field-verified alerts."""
    return tools.run_tool("field_report", {"asset_id": asset_id})


@mcp.tool()
def research(question: str) -> dict:
    """Grounded, cited answer from the runbooks (agentic RAG); abstains without evidence."""
    return tools.run_tool("research", {"question": question})


@mcp.tool()
def search_knowledge(query: str, k: int = 3) -> dict:
    """Search engineering runbooks and sensor guides."""
    return tools.run_tool("search_knowledge", {"query": query, "k": k})


if __name__ == "__main__":
    mcp.run()
