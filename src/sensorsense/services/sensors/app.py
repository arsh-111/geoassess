"""Standalone sensors service: uvicorn sensorsense.services.sensors.app:app --port 8102"""

from __future__ import annotations

from ..common.app_factory import build_service_app
from ..gateway.lifespan import lifespan
from .router import router


def create_app():
    return build_service_app("SensorSense sensors", [router], lifespan=lifespan)


app = create_app()
