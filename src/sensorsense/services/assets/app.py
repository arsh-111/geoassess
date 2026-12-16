"""Standalone assets service: uvicorn sensorsense.services.assets.app:app --port 8101"""

from __future__ import annotations

from ..common.app_factory import build_service_app
from ..gateway.lifespan import lifespan
from .router import router
from .static import router as static_router


def create_app():
    app = build_service_app("SensorSense assets", [router], lifespan=lifespan)
    app.include_router(static_router)                 # /static/models/*
    return app


app = create_app()
