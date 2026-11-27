import json
import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from .request_id import request_id_var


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


def _parse(body: bytes):
    try:
        return json.loads(body)
    except ValueError:
        return None


def _message(parsed, body: bytes) -> str:
    if isinstance(parsed, dict):
        err = parsed.get("error")
        if isinstance(err, dict) and err.get("message"):
            return str(err["message"])
        detail = parsed.get("detail")
        if isinstance(detail, dict):
            inner = detail.get("error")
            if isinstance(inner, dict) and inner.get("message"):
                return str(inner["message"])
        if isinstance(detail, list) and detail and isinstance(detail[0], dict) and detail[0].get("msg"):
            return str(detail[0]["msg"])
    return body.decode("utf-8", errors="replace")[:200]


def _error_type(parsed) -> str | None:
    if isinstance(parsed, dict):
        detail = parsed.get("detail")
        if isinstance(detail, dict) and isinstance(detail.get("error"), dict):
            return detail["error"].get("type")
    return None


def normalize_upstream_error(status: int, body: bytes) -> ApiError:
    parsed = _parse(body)
    if status in (401, 403):
        return ApiError("upstream_unauthorized", 502, "Upstream rejected the server's API key.", False)
    if status == 404:
        if _error_type(parsed) == "model_not_found":
            return ApiError("model_not_found", 404, _message(parsed, body), False)
        return ApiError("not_found", 404, "Resource not found.", False)
    if status == 429:
        return ApiError("rate_limited", 429, "Rate limited by upstream.", True)
    if status >= 500:
        code = status if status in (502, 503, 504) else 502
        return ApiError("upstream_unavailable", code, f"Upstream returned {status}.", True)
    return ApiError("invalid_request", 400, _message(parsed, body), False)


def validation_message(errors) -> str:
    """First validation error as "<field path>: <msg>", e.g. "top_p: Input should be greater than 0"."""
    if not errors:
        return "Invalid request."
    first = errors[0]
    msg = str(first.get("msg", "Invalid request."))
    loc = [str(part) for part in first.get("loc", ()) if part != "body"]
    return f"{'.'.join(loc)}: {msg}" if loc else msg


def normalize_stream_error(error: dict) -> ApiError:
    """Map an in-stream `{"error": {...}}` payload (vLLM/OpenAI style) to our envelope."""
    code = error.get("code")
    if isinstance(code, str) and code.isdigit():
        code = int(code)
    status = code if isinstance(code, int) and not isinstance(code, bool) and 400 <= code <= 599 else 500
    return normalize_upstream_error(status, json.dumps({"error": error}).encode())


def transport_error() -> ApiError:
    return ApiError("upstream_unreachable", 504, "Could not reach upstream.", True)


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
        logging.getLogger("bff").exception("unhandled exception")
        return respond(ApiError("internal_error", 500, "Internal server error.", False))
