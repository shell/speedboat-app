import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from .obs.logging import log_event
from .obs.request_id import request_id_var


class ApiError(Exception):
    def __init__(self, type: str, status: int, message: str, retryable: bool):
        super().__init__(message)
        self.type = type
        self.status = status
        self.message = message
        self.retryable = retryable


def error_body(err: ApiError, request_id: str | None) -> dict:
    return {
        "error": {
            "type": err.type,
            "code": err.status,
            "message": err.message,
            "request_id": request_id,
            "retryable": err.retryable,
        }
    }


def validation_message(errors) -> str:
    """First validation error as "<field path>: <msg>", e.g. "top_p: Input should be greater than 0"."""
    if not errors:
        return "Invalid request."
    first = errors[0]
    msg = str(first.get("msg", "Invalid request."))
    loc = [str(part) for part in first.get("loc", ()) if part != "body"]
    return f"{'.'.join(loc)}: {msg}" if loc else msg


def install_error_handlers(app: FastAPI) -> None:
    def respond(err: ApiError) -> JSONResponse:
        return JSONResponse(error_body(err, request_id_var.get()), status_code=err.status)

    @app.exception_handler(ApiError)
    async def _api_error(request: Request, exc: ApiError):
        return respond(exc)

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException):
        kind = "not_found" if exc.status_code == 404 else "invalid_request"
        return respond(ApiError(kind, exc.status_code, str(exc.detail), False))

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError):
        return respond(ApiError("invalid_request", 400, validation_message(exc.errors()), False))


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
            err = ApiError("internal_error", 500, "Internal server error.", False)
            await JSONResponse(error_body(err, request_id_var.get()), status_code=500)(scope, receive, send)
