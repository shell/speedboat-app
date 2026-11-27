"""Small helpers for raw ASGI scopes and messages (header names are case-insensitive)."""

from typing import Any


def get_header(scope: dict[str, Any], name: str) -> str | None:
    """First value of request header `name`, decoded as latin-1 per the HTTP spec."""
    key = name.lower().encode()
    for k, v in scope.get("headers", []):
        if k.lower() == key:
            return v.decode("latin-1")
    return None


def with_header(message: dict[str, Any], name: str, value: str) -> dict[str, Any]:
    """Copy of an `http.response.start` message with `name` set to `value` (replacing any existing one)."""
    key = name.lower().encode()
    headers = [(k, v) for k, v in message.get("headers", []) if k.lower() != key]
    return {**message, "headers": [*headers, (key, value.encode("latin-1"))]}
