"""Standalone assets service: uvicorn sensorsense.services.assets.app:app --port 8101"""

from __future__ import annotations

from ..common.app_factory import build_service_app
from ..gateway.lifespan import lifespan
from .router import router


def create_app():
    return build_service_app("SensorSense assets", [router], lifespan=lifespan)


app = create_app()
