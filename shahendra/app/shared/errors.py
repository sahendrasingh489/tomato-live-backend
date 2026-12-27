import logging
from collections.abc import Sequence
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError
from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from starlette.exceptions import HTTPException

log = logging.getLogger("app.errors")

STATUS = {
    "VALIDATION_ERROR": 400,
    "IDEMPOTENCY_KEY_REQUIRED": 400,
    "UNAUTHENTICATED": 401,
    "INVALID_CREDENTIALS": 401,
    "INVALID_SIGNATURE": 401,
    "STALE_SIGNATURE": 401,
    "FORBIDDEN": 403,
    "NOT_FOUND": 404,
    "EMAIL_TAKEN": 409,
    "ILLEGAL_TRANSITION": 409,
    "PAYMENT_REQUIRED": 409,
    "RIDER_NOT_ASSIGNED": 409,
    "OFFER_EXPIRED": 409,
    "OFFER_REVOKED": 409,
    "IDEMPOTENCY_KEY_REUSED": 422,
    "AMOUNT_MISMATCH": 422,
}
HTTP_CODES = {401: "UNAUTHENTICATED", 403: "FORBIDDEN", 404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED"}


class AppError(Exception):
    def __init__(self, code: str, message: str, details: Sequence[Any] = ()) -> None:
        super().__init__(message)
        self.code = code
        self.status = STATUS[code]
        self.message = message
        self.details = list(details)


class ErrorInfo(BaseModel):
    code: str
    message: str
    details: list[Any]
    request_id: str


class ErrorBody(BaseModel):
    error: ErrorInfo


def error_docs(*statuses: int) -> dict[int | str, dict[str, Any]]:
    """OpenAPI entries for the error responses of an endpoint."""
    return {s: {"model": ErrorBody} for s in statuses}


def error_response(
    request: Request, status: int, code: str, message: str, details: Sequence[Any] = ()
) -> JSONResponse:
    request_id = getattr(request.state, "request_id", "")
    info = ErrorInfo(code=code, message=message, details=list(details), request_id=request_id)
    headers = {"X-Request-ID": request_id} if request_id else {}
    if status == 401:
        headers["WWW-Authenticate"] = "Bearer"
    return JSONResponse(ErrorBody(error=info).model_dump(), status_code=status, headers=headers)


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def on_app_error(request: Request, err: AppError) -> JSONResponse:
        return error_response(request, err.status, err.code, err.message, err.details)

    @app.exception_handler(RequestValidationError)
    async def on_validation(request: Request, err: RequestValidationError) -> JSONResponse:
        details = [{"field": ".".join(map(str, e["loc"])), "message": e["msg"]} for e in err.errors()]
        return error_response(request, 400, "VALIDATION_ERROR", "Request is invalid", details)

    @app.exception_handler(HTTPException)
    async def on_http(request: Request, err: HTTPException) -> JSONResponse:
        return error_response(
            request, err.status_code, HTTP_CODES.get(err.status_code, "HTTP_ERROR"), err.detail
        )

    async def on_unavailable(request: Request, err: Exception) -> JSONResponse:
        log.error("dependency unavailable", exc_info=err)
        return error_response(request, 503, "UNAVAILABLE", "Service temporarily unavailable")

    for kind in (
        ConnectionError,  # raised as is by asyncpg when Postgres refuses the connection
        TimeoutError,
        InterfaceError,
        OperationalError,
        PoolTimeoutError,
        RedisConnectionError,
        RedisTimeoutError,
    ):
        app.add_exception_handler(kind, on_unavailable)

    @app.exception_handler(DBAPIError)
    async def on_db_error(request: Request, err: DBAPIError) -> JSONResponse:
        if err.connection_invalidated:
            return await on_unavailable(request, err)
        log.error("database error", exc_info=err)
        return error_response(request, 500, "INTERNAL", "Internal server error")

    @app.exception_handler(Exception)
    async def on_unhandled(request: Request, err: Exception) -> JSONResponse:
        log.error("unhandled error", exc_info=err)
        return error_response(request, 500, "INTERNAL", "Internal server error")
