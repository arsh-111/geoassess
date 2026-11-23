"""FastAPI service. Run: uvicorn sensorsense.api:app --reload

    /docs                       interactive API documentation
    /viewer/                    3D BIM + CesiumJS dashboard
    /bim/model                  BIM model (elements, meshes, instruments) used by the viewer
    /fleet/status               status of every instrument
    /sensors/{id}/...           per-instrument analytics
    /ask, /research             agent and agentic RAG
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__, agent, tools
from .bim import build_bim_model

WEB_DIR = Path(__file__).resolve().parent / "web"

app = FastAPI(title="SensorSense", version=__version__,
              description="Dam monitoring analytics, root cause analysis and agentic RAG.")
app.mount("/viewer", StaticFiles(directory=WEB_DIR, html=True), name="viewer")


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=500)


def _call(tool: str, **args) -> dict:
    """Run a tool and turn its error-as-data into an HTTP error."""
    result = tools.run_tool(tool, args)
    if "error" in result:
        status = 404 if result["error"].startswith("Unknown sensor") else 422
        raise HTTPException(status_code=status, detail=result["error"])
    return result


@app.get("/", include_in_schema=False)
def root() -> RedirectResponse:
    return RedirectResponse("/viewer/")


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "version": __version__}


@app.get("/bim/model")
def bim_model() -> dict:
    return build_bim_model()


@app.get("/fleet/status")
def fleet_status() -> dict:
    return _call("fleet_status")


@app.get("/sensors")
def sensors() -> dict:
    return _call("list_sensors")


@app.get("/sensors/{sensor_id}/summary")
def summary(sensor_id: str) -> dict:
    return _call("get_summary", sensor_id=sensor_id)


@app.get("/sensors/{sensor_id}/series")
def series(sensor_id: str, freq: str = Query("D", pattern="^(h|6h|D|d)$"),
           days: int = Query(730, ge=1, le=730)) -> dict:
    result = tools.get_series(sensor_id, freq, days) if sensor_id.upper() in tools.data.SENSORS \
        else None
    if result is None:
        raise HTTPException(status_code=404, detail=f"Unknown sensor '{sensor_id}'")
    return result


@app.get("/sensors/{sensor_id}/health")
def sensor_health(sensor_id: str) -> dict:
    return _call("health_check", sensor_id=sensor_id)


@app.get("/sensors/{sensor_id}/quality")
def data_quality(sensor_id: str) -> dict:
    return _call("check_data_quality", sensor_id=sensor_id)


@app.get("/sensors/{sensor_id}/rca")
def root_cause(sensor_id: str) -> dict:
    return _call("root_cause_analysis", sensor_id=sensor_id)


@app.get("/sensors/{sensor_id}/lag")
def response_lag(sensor_id: str, driver: str = "rainfall") -> dict:
    return _call("analyze_lag", sensor_id=sensor_id, driver=driver)


@app.get("/sensors/{sensor_id}/changepoints")
def changepoints(sensor_id: str, on: str = "residual") -> dict:
    return _call("detect_changepoints", sensor_id=sensor_id, on=on)


@app.get("/sensors/{sensor_id}/hysteresis")
def hysteresis(sensor_id: str, load: str = "reservoir", include_loop: bool = False) -> dict:
    return _call("analyze_hysteresis", sensor_id=sensor_id, load=load,
                 include_loop=include_loop)


@app.get("/sensors/{sensor_id}/forecast")
def forecast(sensor_id: str, horizon_hours: int = 72) -> dict:
    return _call("forecast", sensor_id=sensor_id, horizon_hours=horizon_hours)


@app.post("/ask")
def ask(req: AskRequest) -> dict:
    return agent.answer(req.question)


@app.post("/research")
def research(req: AskRequest) -> dict:
    """Agentic RAG over the runbooks: cited answer, rewrite count and full graph trace."""
    return _call("research", question=req.question)
