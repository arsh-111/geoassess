"""MCP server exposing the SensorSense analytics to any MCP client (Claude Desktop, Claude Code).

Run (stdio):  python -m sensorsense.mcp_server
Requires:     pip install -r requirements-extras.txt

Each MCP tool is a thin wrapper over ``tools.run_tool``, so the MCP surface, the REST API and
the built-in agent share one implementation, one input validation and one error format.
"""

from __future__ import annotations

from mcp.server.fastmcp import FastMCP

from . import tools

mcp = FastMCP("sensorsense")


@mcp.tool()
def list_sensors() -> dict:
    """List all dam instruments with type, unit, zone and location."""
    return tools.run_tool("list_sensors")


@mcp.tool()
def fleet_status() -> dict:
    """OK/WATCH/ALERT status of every instrument on the dam."""
    return tools.run_tool("fleet_status")


@mcp.tool()
def health_check(sensor_id: str) -> dict:
    """Status of one instrument from its driver-corrected residual, data quality and alert
    level, with reasons."""
    return tools.run_tool("health_check", {"sensor_id": sensor_id})


@mcp.tool()
def root_cause_analysis(sensor_id: str) -> dict:
    """Ranked root-cause hypotheses with evidence for/against, actions and runbook citations."""
    return tools.run_tool("root_cause_analysis", {"sensor_id": sensor_id})


@mcp.tool()
def analyze_lag(sensor_id: str, driver: str = "rainfall") -> dict:
    """Response lag (hours) behind 'rainfall', 'reservoir' or 'temperature'. CCF, DTW, Granger
    and LightGBM must agree (>= 3 of 4) for the lag to be accepted."""
    return tools.run_tool("analyze_lag", {"sensor_id": sensor_id, "driver": driver})


@mcp.tool()
def detect_changepoints(sensor_id: str, on: str = "residual") -> dict:
    """PELT changepoints on the driver-corrected 'residual' (default) or the 'raw' series."""
    return tools.run_tool("detect_changepoints", {"sensor_id": sensor_id, "on": on})


@mcp.tool()
def analyze_hysteresis(sensor_id: str, load: str = "reservoir") -> dict:
    """Hysteresis loop metrics against 'reservoir' or 'temperature' load cycles."""
    return tools.run_tool("analyze_hysteresis", {"sensor_id": sensor_id, "load": load})


@mcp.tool()
def forecast(sensor_id: str, horizon_hours: int = 72) -> dict:
    """Forecast 6-72 h ahead with calibrated 90 % conformal (CQR) intervals."""
    return tools.run_tool("forecast", {"sensor_id": sensor_id, "horizon_hours": horizon_hours})


@mcp.tool()
def check_data_quality(sensor_id: str) -> dict:
    """Gaps, stuck values, spikes, steps and out-of-range readings in the last 60 days."""
    return tools.run_tool("check_data_quality", {"sensor_id": sensor_id})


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
