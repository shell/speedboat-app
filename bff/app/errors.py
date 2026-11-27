"""The error type every layer raises, and its wire shape."""

from enum import StrEnum


class ErrorType(StrEnum):
    """Public `error.type` values. Clients branch on these (web/src/lib/errorCopy.ts),
    so adding, renaming or removing one is an API change."""

    INVALID_REQUEST = "invalid_request"
    NOT_FOUND = "not_found"
    MODEL_NOT_FOUND = "model_not_found"
    RATE_LIMITED = "rate_limited"
    UNAUTHENTICATED = "unauthenticated"
    FORBIDDEN = "forbidden"
    ORG_KEY_MISSING = "org_key_missing"
    ORG_KEY_REJECTED = "org_key_rejected"
    MODEL_NOT_AVAILABLE = "model_not_available"
    AUTH_UNAVAILABLE = "auth_unavailable"
    UPSTREAM_UNAVAILABLE = "upstream_unavailable"
    UPSTREAM_UNREACHABLE = "upstream_unreachable"
    UPSTREAM_DROPPED = "upstream_dropped"
    INTERNAL_ERROR = "internal_error"


class ApiError(Exception):
    def __init__(self, type: ErrorType, status: int, message: str, retryable: bool):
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
