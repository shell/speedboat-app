"""Map Parasail error responses onto our ApiError envelope.

Parasail (and the mock) answer errors in several shapes: `{error: {...}}`,
FastAPI's `{detail: {error: {...}}}` and `{detail: [...]}`, plain text on a
real-API 401, and `{"error": {...}}` frames inside an SSE stream.
"""

import json

from ..errors import ApiError, ErrorType
from ..http_utils.misc import is_error_status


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
    if status == 401:
        return ApiError(ErrorType.ORG_KEY_REJECTED, 502, "Parasail rejected your organization's API key.", False)
    if status == 403:
        return ApiError(ErrorType.MODEL_NOT_AVAILABLE, 403, "Your organization's API key can't use this model.", False)
    if status == 404:
        if _error_type(parsed) == "model_not_found":
            return ApiError(ErrorType.MODEL_NOT_FOUND, 404, _message(parsed, body), False)
        return ApiError(ErrorType.NOT_FOUND, 404, "Resource not found.", False)
    if status == 429:
        return ApiError(ErrorType.RATE_LIMITED, 429, "Rate limited by upstream.", True)
    if status >= 500:
        code = status if status in (502, 503, 504) else 502
        return ApiError(ErrorType.UPSTREAM_UNAVAILABLE, code, f"Upstream returned {status}.", True)
    return ApiError(ErrorType.INVALID_REQUEST, 400, _message(parsed, body), False)


def normalize_stream_error(error: dict) -> ApiError:
    """Map an in-stream `{"error": {...}}` payload (vLLM/OpenAI style) to our envelope."""
    code = error.get("code")
    if isinstance(code, str) and code.isdigit():
        code = int(code)
    status = code if is_error_status(code) else 500
    return normalize_upstream_error(status, json.dumps({"error": error}).encode())


def transport_error() -> ApiError:
    return ApiError(ErrorType.UPSTREAM_UNREACHABLE, 504, "Could not reach upstream.", True)


def unexpected_models_body() -> ApiError:
    return ApiError(ErrorType.UPSTREAM_UNAVAILABLE, 502, "Upstream returned an unexpected models response.", True)
