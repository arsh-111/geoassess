"""HTTP layer of the analytics service."""

from __future__ import annotations

from fastapi import APIRouter, Query

from ..common.routing import contract_route
from . import service

router = APIRouter()


@contract_route(router, "get_asset_status")
def get_asset_status(asset_id: str):
    return service.asset_status(asset_id)


@contract_route(router, "get_timeline")
def get_timeline(asset_id: str):
    return service.timeline(asset_id)


@contract_route(router, "get_health")
def get_health(asset_id: str, code: str):
    return service.health_of(asset_id, code)


@contract_route(router, "get_quality")
def get_quality(asset_id: str, code: str, days: int = Query(60)):
    return service.quality_of(asset_id, code, days)


@contract_route(router, "get_root_cause")
def get_root_cause(asset_id: str, code: str):
    return service.root_cause(asset_id, code)


@contract_route(router, "get_lag")
def get_lag(asset_id: str, code: str, driver: str = Query("rainfall")):
    return service.lag_of(asset_id, code, driver)


@contract_route(router, "get_changepoints")
def get_changepoints(asset_id: str, code: str, on: str = Query("residual")):
    return service.changepoints_of(asset_id, code, on)


@contract_route(router, "get_hysteresis")
def get_hysteresis(asset_id: str, code: str, load: str = Query("water_level"),
                   include_loop: bool = Query(False)):
    return service.hysteresis_of(asset_id, code, load, include_loop)


@contract_route(router, "get_forecast")
def get_forecast(asset_id: str, code: str, horizon_hours: int = Query(72)):
    return service.forecast_of(asset_id, code, horizon_hours)
