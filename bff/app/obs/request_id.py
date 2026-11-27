"""The request ID: the context variable that carries it and the rule for accepting one.

An incoming X-Request-ID is kept only if it matches [A-Za-z0-9_-]{8,64}; anything else
is replaced by a fresh UUID, so clients cannot inject text into logs through it.
"""

import re
import uuid
from contextvars import ContextVar

_VALID = re.compile(r"[A-Za-z0-9_-]{8,64}")

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)


def resolve_request_id(header: str | None) -> str:
    if header and _VALID.fullmatch(header):
        return header
    return uuid.uuid4().hex
