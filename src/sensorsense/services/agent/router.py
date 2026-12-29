"""HTTP layer of the agent service."""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from ...contracts import schemas as s
from ..common.routing import contract_route
from . import service

router = APIRouter()


@contract_route(router, "ask")
def ask(asset_id: str, body: s.AskRequest):
    return service.ask(asset_id, body.question)


@contract_route(router, "ask_stream")
def ask_stream(asset_id: str, body: s.AskRequest):
    return StreamingResponse(service.ask_events(asset_id, body.question),
                             media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@contract_route(router, "research")
def research(body: s.AskRequest):
    return service.research(body.question)
