"""HTTP layer of the InSAR layer (contract service "assets")."""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import Response

from ..common.routing import contract_route
from . import service

router = APIRouter()


@contract_route(router, "get_insar_layer")
def get_insar_layer(asset_id: str):
    return service.get_layer(asset_id)


@contract_route(router, "get_insar_point")
def get_insar_point(asset_id: str, pid: str):
    return service.get_point(asset_id, pid)


@contract_route(router, "delete_insar_layer")
def delete_insar_layer(asset_id: str):
    service.delete_layer(asset_id)
    return Response(status_code=204)
