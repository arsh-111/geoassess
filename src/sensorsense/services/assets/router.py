"""HTTP layer of the assets service."""

from __future__ import annotations

from fastapi import APIRouter, Path, Query, Response

from ...contracts import schemas as s
from ..common.routing import contract_route
from . import service

router = APIRouter()
AssetId = Path(..., description="Asset slug")


@contract_route(router, "list_assets")
def list_assets(type: str | None = Query(None), q: str | None = Query(None)):
    return service.list_assets(type, q)


@contract_route(router, "create_asset")
def create_asset(body: s.AssetCreate):
    return service.create_asset(body)


@contract_route(router, "get_asset")
def get_asset(asset_id: str = AssetId):
    return service.get_asset(asset_id)


@contract_route(router, "update_asset")
def update_asset(body: s.AssetUpdate, asset_id: str = AssetId):
    return service.update_asset(asset_id, body)


@contract_route(router, "delete_asset")
def delete_asset(asset_id: str = AssetId):
    service.delete_asset(asset_id)
    return Response(status_code=204)


@contract_route(router, "get_asset_model")
def get_asset_model(asset_id: str = AssetId):
    return service.get_model(asset_id)


@contract_route(router, "get_asset_scene")
def get_asset_scene(asset_id: str = AssetId):
    return service.get_scene(asset_id)


@contract_route(router, "list_model_library")
def list_model_library(asset_type: str | None = Query(None)):
    return service.list_model_library(asset_type)


@contract_route(router, "add_external_model")
def add_external_model(body: s.ExternalModelCreate, asset_id: str = AssetId):
    return service.add_external_model(asset_id, body)


@contract_route(router, "remove_external_model")
def remove_external_model(asset_id: str = AssetId, model_id: str = Path(...)):
    service.remove_external_model(asset_id, model_id)
    return Response(status_code=204)
