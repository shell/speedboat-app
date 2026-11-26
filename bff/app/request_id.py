import re
import uuid
from contextvars import ContextVar

REQUEST_ID_HEADER = "X-Request-ID"
_VALID = re.compile(r"[A-Za-z0-9_-]{8,64}")

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)


def resolve_request_id(header: str | None) -> str:
    if header and _VALID.fullmatch(header):
        return header
    return uuid.uuid4().hex
