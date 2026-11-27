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

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception):
        log_event("http.unhandled_exception", logging.ERROR, exc_info=True)
        return respond(ApiError("internal_error", 500, "Internal server error.", False))
