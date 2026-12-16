"""HTTP layer: design envelopes, TARP plans and status, escalations, audit log (contract
service "analytics")."""

from __future__ import annotations

from fastapi import APIRouter, Query
from fastapi.responses import Response

from ...contracts import schemas as s
from ..audit import service as audit
from ..common.routing import contract_route
from . import service

router = APIRouter()


@contract_route(router, "get_envelope")
def get_envelope(asset_id: str, code: str):
    return service.get_envelope(asset_id, code)


@contract_route(router, "put_envelope")
def put_envelope(asset_id: str, code: str, body: s.DesignEnvelopeCreate):
    return service.put_envelope(asset_id, code, body)


@contract_route(router, "delete_envelope")
def delete_envelope(asset_id: str, code: str):
    service.delete_envelope(asset_id, code)
    return Response(status_code=204)


@contract_route(router, "get_tarp_plan")
def get_tarp_plan(asset_id: str, code: str):
    return service.get_plan(asset_id, code)


@contract_route(router, "put_tarp_plan")
def put_tarp_plan(asset_id: str, code: str, body: s.TarpPlanCreate):
    return service.put_plan(asset_id, code, body)


@contract_route(router, "get_tarp_status")
def get_tarp_status(asset_id: str, code: str, since: str | None = Query(None)):
    return service.tarp_status(asset_id, code, since)


@contract_route(router, "list_escalations")
def list_escalations(asset_id: str, status: str | None = Query(None),
                     include_historical: bool = Query(True)):
    return service.list_escalations(asset_id, status, include_historical)


@contract_route(router, "update_escalation")
def update_escalation(asset_id: str, escalation_id: str, body: s.EscalationUpdate):
    return service.update_escalation(asset_id, escalation_id, body)


@contract_route(router, "list_audit_events")
def list_audit_events(asset_id: str, limit: int = Query(100), offset: int = Query(0),
                      entity_type: str | None = Query(None)):
    return audit.list_events(asset_id, limit, offset, entity_type)
