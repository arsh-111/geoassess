"""Compatibility entry point: the API now lives in ``sensorsense.services.gateway``.

    uvicorn sensorsense.api:app     ==   uvicorn sensorsense.services.gateway.app:app
"""

from .services.gateway.app import app, create_app

__all__ = ["app", "create_app"]
