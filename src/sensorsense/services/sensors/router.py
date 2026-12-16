"""HTTP layer of the sensors service."""

from __future__ import annotations

from fastapi import APIRouter, Query, Response

from ...contracts import schemas as s
from ..common.routing import BY_OPERATION, contract_route
from . import raw_service, service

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
                 start: str | None = Query(None), end: str | None = Query(None),
                 layer: s.ReadingLayer = "reduced"):
    return service.get_readings(asset_id, code, freq, start, end, layer)


@contract_route(router, "ingest_readings")
def ingest_readings(asset_id: str, code: str, body: s.ReadingBatch):
    return service.ingest_readings(asset_id, code, body)


@contract_route(router, "ingest_raw_readings")
def ingest_raw_readings(asset_id: str, code: str, body: s.RawUnitBatch):
    return raw_service.ingest_raw(asset_id, code, body)


@contract_route(router, "ingest_manual_readings")
def ingest_manual_readings(asset_id: str, code: str, body: s.ManualBatch):
    return raw_service.ingest_manual(asset_id, code, body)


@contract_route(router, "ingest_profile_readings")
def ingest_profile_readings(asset_id: str, code: str, body: s.ProfileBatch):
    return raw_service.ingest_profile(asset_id, code, body)


@contract_route(router, "get_profile")
def get_profile(asset_id: str, code: str, start: str | None = Query(None),
                end: str | None = Query(None), max_surveys: int = 12):
    t0, t1 = service._parse_time(start, "start"), service._parse_time(end, "end")
    return raw_service.get_profile(asset_id, code, max_surveys, t0, t1)


@contract_route(router, "list_calibrations")
def list_calibrations(asset_id: str, code: str):
    return raw_service.list_calibrations(asset_id, code)


@contract_route(router, "add_calibration")
def add_calibration(asset_id: str, code: str, body: s.CalibrationCreate):
    return raw_service.add_calibration(asset_id, code, body)


if "list_manual_readings" in BY_OPERATION:          # R-frontend-2, once in the contract
    @contract_route(router, "list_manual_readings")
    def list_manual_readings(asset_id: str, code: str, start: str | None = Query(None),
                             end: str | None = Query(None)):
        t0, t1 = service._parse_time(start, "start"), service._parse_time(end, "end")
        return raw_service.list_manual(asset_id, code, t0, t1)
