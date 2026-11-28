"""Domain errors raised by service.py modules (no HTTP types). Routers map them to
RFC 7807 problem details: NotFound -> 404, Conflict -> 409, Invalid -> 422."""

from __future__ import annotations


class DomainError(Exception):
    status = 400
    title = "Bad request"

    def __init__(self, detail: str):
        super().__init__(detail)
        self.detail = detail


class NotFound(DomainError):
    status = 404
    title = "Not Found"


class Conflict(DomainError):
    status = 409
    title = "Conflict"


class Invalid(DomainError):
    status = 422
    title = "Unprocessable request"


class Unavailable(DomainError):
    """A server-side component (e.g. an analytics module) is missing -> 503."""

    status = 503
    title = "Service Unavailable"
