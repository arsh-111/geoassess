"""Register handlers with the metadata of ``contracts.endpoints.ENDPOINTS`` so that method,
path, operation_id, status code, response model and documented errors match the contract."""

from __future__ import annotations

from collections.abc import Callable

from fastapi import APIRouter
from fastapi.responses import JSONResponse, Response

from ...contracts import schemas as s
from ...contracts.endpoints import ENDPOINTS, Endpoint, responses_of

BY_OPERATION: dict[str, Endpoint] = {e.operation_id: e for e in ENDPOINTS}
PROBLEM = {"model": s.Problem, "content": {"application/problem+json": {}}}


def contract_route(router: APIRouter, operation_id: str) -> Callable:
    e = BY_OPERATION[operation_id]

    def decorator(fn: Callable) -> Callable:
        router.add_api_route(
            e.path, fn, methods=[e.method], operation_id=e.operation_id, summary=e.summary,
            tags=[e.service], status_code=e.status_code, response_model=e.response,
            response_class=Response if e.response is None else JSONResponse,
            responses=responses_of(e, PROBLEM))
        return fn

    return decorator


def endpoints_of(service: str) -> list[Endpoint]:
    return [e for e in ENDPOINTS if e.service == service]
