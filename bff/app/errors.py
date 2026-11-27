"""The error type every layer raises, and its wire shape."""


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
