"""HTTP layer of the field workflow."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, File, UploadFile
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool

from ...contracts import schemas as s
from ..common.routing import contract_route
from . import service

router = APIRouter()


@contract_route(router, "list_reading_flags")
def list_reading_flags(asset_id: str, code: str):
    return service.list_flags(asset_id, code)


@contract_route(router, "flag_readings")
def flag_readings(asset_id: str, code: str, body: s.ReadingFlagRequest):
    return service.set_flags(asset_id, code, body, flag=True)


@contract_route(router, "unflag_readings")
def unflag_readings(asset_id: str, code: str, body: s.ReadingFlagRequest):
    return service.set_flags(asset_id, code, body, flag=False)


@contract_route(router, "list_inspections")
def list_inspections(asset_id: str):
    return service.list_inspections(asset_id)


@contract_route(router, "create_inspection")
def create_inspection(asset_id: str, body: s.InspectionCreate):
    return service.create_inspection(asset_id, body)


@contract_route(router, "add_inspection_photo")
async def add_inspection_photo(asset_id: str, inspection_id: str,
                               file: Annotated[UploadFile, File()]):
    data = await file.read(service.max_photo_bytes() + 1)   # at most the limit + 1 byte
    # the database and disk work is blocking: keep it off the event loop
    return await run_in_threadpool(service.add_photo, asset_id, inspection_id, data)


@contract_route(router, "get_inspection_photo")
def get_inspection_photo(asset_id: str, inspection_id: str, photo_id: str):
    path, ctype = service.photo_file(asset_id, inspection_id, photo_id)
    return FileResponse(path, media_type=ctype,
                        headers={"X-Content-Type-Options": "nosniff",
                                 "Cache-Control": "private, max-age=86400"})
