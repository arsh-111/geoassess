"""Standalone analytics service: uvicorn sensorsense.services.analytics.app:app --port 8103"""

from __future__ import annotations

from ..common.app_factory import build_service_app
from ..escalation.router import router as escalation_router
from ..gateway.lifespan import lifespan
from .router import router


def create_app():
    return build_service_app("SensorSense analytics", [router, escalation_router],
                             lifespan=lifespan)


app = create_app()
