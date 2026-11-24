"""Build a FastAPI app for one or more service routers (standalone service or gateway)."""

from __future__ import annotations

from collections.abc import Iterable

from fastapi import APIRouter, FastAPI

from ... import __version__
from ...contracts.endpoints import API_PREFIX
from .problem import install_problem_handlers


def build_service_app(title: str, routers: Iterable[APIRouter], lifespan=None) -> FastAPI:
    app = FastAPI(title=title, version=__version__, lifespan=lifespan,
                  description="SensorSense API (see contracts/API.md). Errors are RFC 7807 "
                              "application/problem+json.")
    install_problem_handlers(app)
    for r in routers:
        app.include_router(r, prefix=API_PREFIX)

    @app.get("/health", include_in_schema=False)
    def health() -> dict:
        return {"status": "ok", "version": __version__}

    return app
