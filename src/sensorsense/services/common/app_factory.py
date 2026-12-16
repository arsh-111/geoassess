"""Build a FastAPI app for one or more service routers (standalone service or gateway)."""

from __future__ import annotations

from collections.abc import Iterable

from fastapi import APIRouter, FastAPI, Request
from starlette.concurrency import run_in_threadpool

from ... import __version__
from ...contracts.endpoints import API_PREFIX
from . import auth
from .problem import install_problem_handlers, problem


def build_service_app(title: str, routers: Iterable[APIRouter], lifespan=None) -> FastAPI:
    app = FastAPI(title=title, version=__version__, lifespan=lifespan,
                  description="SensorSense API (see contracts/API.md). Errors are RFC 7807 "
                              "application/problem+json.")
    install_problem_handlers(app)
    _install_auth(app)
    for r in routers:
        app.include_router(r, prefix=API_PREFIX)

    @app.get("/health", include_in_schema=False)
    def health() -> dict:
        return {"status": "ok", "version": __version__}

    return app


def _install_auth(app: FastAPI) -> None:
    cfg = auth.settings()             # raises at startup on a half-configured OIDC setup
    if cfg is None:
        return

    @app.middleware("http")
    async def _authenticate(request: Request, call_next):
        path = request.url.path
        if not path.startswith(API_PREFIX) or path in auth.PUBLIC_PATHS:
            return await call_next(request)
        header = request.headers.get("authorization", "")
        if not header.lower().startswith("bearer "):
            return _unauthorized(path, "sign in required (Bearer access token)")
        try:
            p = await run_in_threadpool(auth.verify, header[7:].strip(), cfg)
        except auth.Unauthorized as e:
            return _unauthorized(path, str(e))
        except auth.Forbidden as e:
            return problem(403, str(e), path)
        if not auth.allows(p, request.method, path):
            return problem(403, f"role '{p.role}' may not {request.method} here", path)
        m = auth.ASSET_PATH.match(path)
        if m and not await run_in_threadpool(auth.owns, p, m.group(1)):
            return problem(404, f"asset '{m.group(1)}' not found", path)
        token = auth._current.set(p)
        try:
            return await call_next(request)
        finally:
            auth._current.reset(token)


def _unauthorized(path: str, detail: str):
    r = problem(401, detail, path)
    r.headers["WWW-Authenticate"] = "Bearer"
    return r
