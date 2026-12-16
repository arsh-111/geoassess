"""HTTP layer of the analytics service."""

from __future__ import annotations

from fastapi import APIRouter, Query

from ...contracts import schemas as s
from ..common.routing import contract_route
from . import alerts, model_admin, service, twin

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


@contract_route(router, "get_time_of_failure")
def get_time_of_failure(asset_id: str, code: str, at: str | None = Query(None)):
    return service.time_of_failure(asset_id, code, at)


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


@contract_route(router, "get_synthesis")
def get_synthesis(asset_id: str, code: str):
    return service.synthesis_of(asset_id, code)


@contract_route(router, "get_alert_timeline")
def get_alert_timeline(asset_id: str, since: str | None = Query(None),
                       until: str | None = Query(None)):
    return alerts.alert_timeline(asset_id, since, until)


@contract_route(router, "acknowledge_alert")
def acknowledge_alert(asset_id: str, alert_id: str, body: s.AlertAck):
    return alerts.acknowledge_alert(asset_id, alert_id, body)


@contract_route(router, "get_behaviour")
def get_behaviour(asset_id: str, window_days: int = Query(14)):
    return service.behaviour_of(asset_id, window_days)


@contract_route(router, "list_models")
def list_models(asset_id: str):
    return model_admin.list_models(asset_id)


@contract_route(router, "retrain_models")
def retrain_models(asset_id: str, body: s.RetrainRequest):
    return model_admin.retrain_models(asset_id, body)


@contract_route(router, "get_field_report")
def get_field_report(asset_id: str):
    return twin.field_report(asset_id)


@contract_route(router, "get_zone_summary")
def get_zone_summary(asset_id: str):
    return twin.zone_summary(asset_id)


@contract_route(router, "simulate_what_if")
def simulate_what_if(asset_id: str, code: str, body: s.WhatIfRequest):
    return twin.what_if(asset_id, code, body)
