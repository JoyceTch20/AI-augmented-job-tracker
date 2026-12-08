"""RFC 9457 problem+json responses for every error path."""

from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from careerpilot.shared.errors import (
    AuthenticationError,
    ConflictError,
    DomainError,
    NotFoundError,
    PermissionDeniedError,
    TooManyRequestsError,
    ValidationFailedError,
)
from careerpilot.shared.logging import get_logger

log = get_logger(__name__)
PROBLEM_JSON = "application/problem+json"

_STATUS: list[tuple[type[DomainError], int, str]] = [
    (NotFoundError, 404, "Not found"),
    (ConflictError, 409, "Conflict"),
    (ValidationFailedError, 422, "Validation failed"),
    (AuthenticationError, 401, "Authentication required"),
    (PermissionDeniedError, 403, "Forbidden"),
]


def problem(status: int, title: str, code: str, detail: str = "", **extra: Any) -> JSONResponse:
    body = {"type": "about:blank", "title": title, "status": status, "code": code, "detail": detail}
    body.update(extra)
    return JSONResponse(body, status_code=status, media_type=PROBLEM_JSON)


async def _domain_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, DomainError)  # noqa: S101 - registered for DomainError only
    if isinstance(exc, TooManyRequestsError):
        response = problem(429, "Too many requests", exc.code, exc.detail)
        response.headers["Retry-After"] = str(exc.retry_after)
        return response
    if isinstance(exc, ValidationFailedError) and exc.errors:
        return problem(422, "Validation failed", exc.code, exc.detail, errors=exc.errors)
    for cls, status, title in _STATUS:
        if isinstance(exc, cls):
            return problem(status, title, exc.code, exc.detail)
    return problem(400, "Bad request", exc.code, exc.detail)


async def _validation_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)  # noqa: S101
    errors = [
        {"loc": list(e.get("loc", ())), "msg": e.get("msg", ""), "type": e.get("type", "")}
        for e in exc.errors()
    ]
    return problem(422, "Validation failed", "REQUEST_INVALID", errors=errors)


async def _http_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)  # noqa: S101
    return problem(exc.status_code, str(exc.detail), f"HTTP_{exc.status_code}")


async def _unhandled(_: Request, exc: Exception) -> JSONResponse:
    log.exception("unhandled_error", error_type=type(exc).__name__)
    return problem(500, "Internal server error", "INTERNAL_ERROR")


def register_problem_handlers(app: FastAPI) -> None:
    app.add_exception_handler(DomainError, _domain_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.add_exception_handler(Exception, _unhandled)
