"""HTTP layer of the reports service."""

from __future__ import annotations

from fastapi import APIRouter, Query
from fastapi.responses import FileResponse, Response

from ...contracts import schemas as s
from ..common.routing import contract_route
from . import service

router = APIRouter()
PDF = "application/pdf"


@contract_route(router, "get_report_narrative")
def get_report_narrative(asset_id: str, kind: str = Query("status"),
                         assistant: bool = Query(False)):
    return service.get_narrative(asset_id, kind, assistant)


@contract_route(router, "get_report_pdf")
def get_report_pdf(asset_id: str, kind: str = Query("status"), assistant: bool = Query(False)):
    data, _author = service.render_pdf(asset_id, kind, assistant)
    return Response(data, media_type=PDF, headers={
        "Content-Disposition": f'attachment; filename="{asset_id}-{kind}-report.pdf"'})


@contract_route(router, "list_report_schedules")
def list_report_schedules(asset_id: str):
    return service.list_schedules(asset_id)


@contract_route(router, "create_report_schedule")
def create_report_schedule(asset_id: str, body: s.ReportScheduleCreate):
    return service.create_schedule(asset_id, body)


@contract_route(router, "delete_report_schedule")
def delete_report_schedule(asset_id: str, schedule_id: str):
    service.delete_schedule(asset_id, schedule_id)
    return Response(status_code=204)


@contract_route(router, "list_reports")
def list_reports(asset_id: str):
    return service.list_reports(asset_id)


@contract_route(router, "get_generated_report_pdf")
def get_generated_report_pdf(asset_id: str, report_id: str):
    return FileResponse(service.report_file(asset_id, report_id), media_type=PDF,
                        filename=f"{asset_id}-{report_id}.pdf")
