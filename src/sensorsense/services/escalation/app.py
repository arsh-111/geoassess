"""Standalone escalation service (envelopes, TARP, escalations, audit):
uvicorn sensorsense.services.escalation.app:app --port 8105"""

from __future__ import annotations

from ..common.app_factory import build_service_app
from ..gateway.lifespan import lifespan
from .router import router


def create_app():
    return build_service_app("SensorSense escalation", [router], lifespan=lifespan)


app = create_app()
