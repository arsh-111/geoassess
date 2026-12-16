"""HTTP layer of the catalog service."""

from __future__ import annotations

from fastapi import APIRouter, Query

from ...contracts import schemas as s
from ..common import auth
from ..common.routing import contract_route
from . import service

router = APIRouter()


@contract_route(router, "list_asset_types")
def list_asset_types():
    return service.list_asset_types()


@contract_route(router, "get_auth_config")
def get_auth_config():
    cfg = auth.settings()
    if cfg is None:
        return s.AuthConfig(enabled=False)
    return s.AuthConfig(enabled=True, issuer=cfg.issuer, client_id=cfg.client_id, scope=cfg.scope)


@contract_route(router, "list_sensor_kinds")
def list_sensor_kinds(asset_type: str | None = Query(None)):
    return service.list_sensor_kinds(asset_type)
