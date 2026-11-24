"""HTTP layer of the agent service."""

from __future__ import annotations

from fastapi import APIRouter

from ...contracts import schemas as s
from ..common.routing import contract_route
from . import service

router = APIRouter()


@contract_route(router, "ask")
def ask(asset_id: str, body: s.AskRequest):
    return service.ask(asset_id, body.question)


@contract_route(router, "research")
def research(body: s.AskRequest):
    return service.research(body.question)
