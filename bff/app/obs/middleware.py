import logging
import time

from fastapi.responses import JSONResponse

from ..errors import ApiError, error_body
from ..http_utils.constants import REQUEST_ID_HEADER
from ..request_id import request_id_var, resolve_request_id
from .logging import log_event
from .metrics import Metrics, route_label


class ObservabilityMiddleware:
    """Pure ASGI so streaming responses and disconnects pass through untouched."""

    def __init__(self, app, metrics: Metrics):
        self.app = app
        self.metrics = metrics

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        raw = dict(scope["headers"]).get(REQUEST_ID_HEADER.lower().encode())
        rid = resolve_request_id(raw.decode("latin-1") if raw else None)
        # Not reset afterwards: each request runs in its own task, so the id
        # cannot leak into other requests.
        request_id_var.set(rid)
        status = 500
        response_started = False
        started = time.perf_counter()

        async def send_wrapper(message):
            nonlocal status, response_started
            if message["type"] == "http.response.start":
                status = message["status"]
                response_started = True
                message = {**message, "headers": [*message.get("headers", []),
                                                  (REQUEST_ID_HEADER.lower().encode(), rid.encode())]}
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception:
            # Handle here (not in ServerErrorMiddleware, which sits outside us)
            # so the 500 carries X-Request-ID and is counted/logged once.
            logging.getLogger("bff").exception("unhandled exception")
            if response_started:
                raise
            err = ApiError("internal_error", 500, "Internal server error.", False)
            await JSONResponse(error_body(err, rid), status_code=500)(scope, receive, send_wrapper)
        finally:
            duration = time.perf_counter() - started
            route = route_label(scope["path"])
            self.metrics.http_requests.labels(route, scope["method"], str(status)).inc()
            self.metrics.http_duration.labels(route).observe(duration)
            log_event("http.request", method=scope["method"], path=scope["path"], route=route,
                      status=status, duration_ms=round(duration * 1000, 2))
