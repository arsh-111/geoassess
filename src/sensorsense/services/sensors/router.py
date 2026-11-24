"""HTTP layer of the sensors service."""

from __future__ import annotations

from fastapi import APIRouter, Query, Response

from ...contracts import schemas as s
from ..common.routing import contract_route
from . import service

router = APIRouter()


@contract_route(router, "list_sensors")
def list_sensors(asset_id: str):
    return service.list_sensors(asset_id)


@contract_route(router, "create_sensor")
def create_sensor(asset_id: str, body: s.SensorCreate):
    return service.create_sensor(asset_id, body)


@contract_route(router, "get_sensor")
def get_sensor(asset_id: str, code: str):
    return service.get_sensor(asset_id, code)


@contract_route(router, "update_sensor")
def update_sensor(asset_id: str, code: str, body: s.SensorUpdate):
    return service.update_sensor(asset_id, code, body)


@contract_route(router, "delete_sensor")
def delete_sensor(asset_id: str, code: str):
    service.delete_sensor(asset_id, code)
    return Response(status_code=204)


@contract_route(router, "get_readings")
def get_readings(asset_id: str, code: str, freq: s.Freq = "D",
                 start: str | None = Query(None), end: str | None = Query(None)):
    return service.get_readings(asset_id, code, freq, start, end)


@contract_route(router, "ingest_readings")
def ingest_readings(asset_id: str, code: str, body: s.ReadingBatch):
    return service.ingest_readings(asset_id, code, body)
