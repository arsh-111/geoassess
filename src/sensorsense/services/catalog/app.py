"""Standalone catalog service: uvicorn sensorsense.services.catalog.app:app --port 8100"""

from __future__ import annotations

from ..common.app_factory import build_service_app
from .router import router


def create_app():
    return build_service_app("SensorSense catalog", [router])


app = create_app()
