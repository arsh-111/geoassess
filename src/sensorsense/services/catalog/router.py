"""HTTP layer of the catalog service."""

from __future__ import annotations

from fastapi import APIRouter, Query

from ..common.routing import contract_route
from . import service

router = APIRouter()


@contract_route(router, "list_asset_types")
def list_asset_types():
    return service.list_asset_types()


@contract_route(router, "list_sensor_kinds")
def list_sensor_kinds(asset_type: str | None = Query(None)):
    return service.list_sensor_kinds(asset_type)
