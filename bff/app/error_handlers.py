"""FastAPI/ASGI side of errors: ApiError and framework exceptions become the JSON error envelope."""

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from .errors import ApiError, ErrorType, error_body
from .obs.logging import log_event
from .obs.request_id import request_id_var


def validation_message(errors) -> str:
    """First validation error as "<field path>: <msg>", e.g. "top_p: Input should be greater than 0"."""
    if not errors:
        return "Invalid request."
    first = errors[0]
    msg = str(first.get("msg", "Invalid request."))
    loc = [str(part) for part in first.get("loc", ()) if part != "body"]
    return f"{'.'.join(loc)}: {msg}" if loc else msg


def error_response(err: ApiError) -> JSONResponse:
    """The one place an ApiError becomes an HTTP answer: envelope, status, request id."""
    return JSONResponse(error_body(err, request_id_var.get()), status_code=err.status)


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(request: Request, exc: ApiError):
        return error_response(exc)

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException):
        kind = ErrorType.NOT_FOUND if exc.status_code == 404 else ErrorType.INVALID_REQUEST
        return error_response(ApiError(kind, exc.status_code, str(exc.detail), False))

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError):
        return error_response(ApiError(ErrorType.INVALID_REQUEST, 400, validation_message(exc.errors()), False))


class ErrorBoundaryMiddleware:
    """Last-resort handler: an unhandled exception becomes a 500 `internal_error` envelope.

    Registered just inside ObservabilityMiddleware, so the request id is already
    set and the 500 still gets X-Request-ID, an access log line and a metric.
    Once a response has started (e.g. a stream failing midway) nothing can be
    sent instead, so the exception is logged and re-raised.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def send_wrapper(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception:
            log_event("http.unhandled_exception", logging.ERROR, exc_info=True)
            if started:
                raise
            err = ApiError(ErrorType.INTERNAL_ERROR, 500, "Internal server error.", False)
            await error_response(err)(scope, receive, send)
