"""Standalone agent service: uvicorn sensorsense.services.agent.app:app --port 8104"""

from __future__ import annotations

from ..common.app_factory import build_service_app
from ..gateway.lifespan import lifespan
from .router import router


def create_app():
    return build_service_app("SensorSense agent", [router], lifespan=lifespan)


app = create_app()
