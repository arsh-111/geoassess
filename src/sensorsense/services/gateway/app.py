"""Gateway: one process serving every service (dev / single-container mode).

    uvicorn sensorsense.services.gateway.app:app --port 8000

Mounts all routers under /api/v1, serves library models at /static/models/, installs
problem+json handlers and CORS for the Vite dev server, keeps /docs, and serves frontend/dist
at / with SPA fallback when it has been built.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, RedirectResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from ..agent.router import router as agent_router
from ..analytics.router import router as analytics_router
from ..assets.router import router as assets_router
from ..assets.static import router as static_models_router
from ..catalog.router import router as catalog_router
from ..common.app_factory import build_service_app
from ..escalation.router import router as escalation_router
from ..field.router import router as field_router
from ..insar.router import router as insar_router
from ..reports.router import router as reports_router
from ..sensors.router import router as sensors_router
from .lifespan import lifespan

ROOT = Path(__file__).resolve().parents[4]
FRONTEND_DIST = Path(os.getenv("SENSORSENSE_FRONTEND_DIST", ROOT / "frontend" / "dist"))
CORS_ORIGINS = os.getenv("SENSORSENSE_CORS_ORIGINS",
                         "http://localhost:5173,http://127.0.0.1:5173").split(",")

logging.basicConfig(level=os.getenv("SENSORSENSE_LOG_LEVEL", "INFO"),
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def _mount_frontend(app: FastAPI, dist: Path) -> None:
    """Static SPA with fallback to index.html for client-side routes."""
    root = dist.resolve()
    index = root / "index.html"

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith(("api/", "docs", "openapi.json", "redoc", "static/models")):
            raise StarletteHTTPException(status_code=404, detail=f"/{path} not found")
        target = (root / path).resolve()
        if path and target.is_file() and root in target.parents:
            return FileResponse(target)
        return FileResponse(index)


def create_app() -> FastAPI:
    app = build_service_app("SensorSense API",
                            [catalog_router, assets_router, sensors_router, analytics_router,
                             escalation_router, insar_router, reports_router, field_router,
                             agent_router], lifespan=lifespan)
    app.add_middleware(CORSMiddleware, allow_origins=CORS_ORIGINS, allow_credentials=True,
                       allow_methods=["*"], allow_headers=["*"])
    app.include_router(static_models_router)          # /static/models/* (before the SPA)
    if (FRONTEND_DIST / "index.html").exists():
        _mount_frontend(app, FRONTEND_DIST)
    else:
        @app.get("/", include_in_schema=False)
        def root() -> RedirectResponse:
            return RedirectResponse("/docs")
    return app


app = create_app()
