"""JSON logging to stdout, one object per line.

App code logs only through log_event(): a named event plus fields, never free text.
Every line carries the current request ID. Prompt/response text, the API key and
auth headers must never be passed as fields.
"""

import json
import logging
from datetime import datetime, timezone

from .request_id import request_id_var

LOGGER_NAME = "bff"

_RESERVED = {"ts", "level", "event", "request_id"}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "event": record.getMessage(),
            "request_id": getattr(record, "request_id", None),
        }
        for k, v in getattr(record, "fields", {}).items():
            if k not in _RESERVED:
                payload[k] = v
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_logging(level: str) -> None:
    root = logging.getLogger()
    for h in [h for h in root.handlers if getattr(h, "_bff_json", False)]:
        root.removeHandler(h)
    handler = logging.StreamHandler()
    handler._bff_json = True  # type: ignore[attr-defined]
    handler.setFormatter(JsonFormatter())
    root.addHandler(handler)
    root.setLevel(level)
    for name in ("uvicorn", "uvicorn.error"):
        lg = logging.getLogger(name)
        lg.handlers.clear()
        lg.propagate = True
    # ObservabilityMiddleware writes the access line (http.request, with request_id);
    # uvicorn's own access log would duplicate it without one.
    access = logging.getLogger("uvicorn.access")
    access.handlers.clear()
    access.propagate = False


def log_event(
    event: str,
    level: int = logging.INFO,
    *,
    request_id: str | None = None,
    exc_info: bool = False,
    **fields,
) -> None:
    """The one way app code logs: a JSON line named `event` with `fields`.

    `request_id` overrides the context value (for code running outside the
    request context); `exc_info=True` attaches the current traceback.
    """
    rid = request_id if request_id is not None else request_id_var.get()
    logging.getLogger(LOGGER_NAME).log(level, event, exc_info=exc_info, extra={"fields": fields, "request_id": rid})
