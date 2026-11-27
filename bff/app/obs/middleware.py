"""Edge observability for every HTTP request: request ID, access log line, HTTP metrics."""

import time

from ..http_utils.asgi import get_header, with_header
from ..http_utils.constants import REQUEST_ID_HEADER
from .request_id import request_id_var, resolve_request_id
from .logging import log_event
from .metrics import OTHER_LABEL, Metrics


def route_label(scope) -> str:
    """Matched route template (bounded cardinality); unmatched paths share one label."""
    route = scope.get("route")
    return getattr(route, "path", None) or OTHER_LABEL


class ObservabilityMiddleware:
    """Pure ASGI so streaming responses and disconnects pass through untouched."""

    def __init__(self, app, metrics: Metrics):
        self.app = app
        self.metrics = metrics

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        rid = resolve_request_id(get_header(scope, REQUEST_ID_HEADER))
        # Not reset afterwards: each request runs in its own task, so the id
        # cannot leak into other requests.
        request_id_var.set(rid)
        status = 500
        started = time.perf_counter()

        async def send_wrapper(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                message = with_header(message, REQUEST_ID_HEADER, rid)
            await send(message)

        try:
            # Unhandled exceptions are turned into a 500 envelope by
            # ErrorBoundaryMiddleware just inside this one; anything still
            # raised here started a response already and is recorded as-is.
            await self.app(scope, receive, send_wrapper)
        finally:
            duration = time.perf_counter() - started
            route = route_label(scope)
            self.metrics.http_requests.labels(route, scope["method"], str(status)).inc()
            self.metrics.http_duration.labels(route).observe(duration)
            # Set by get_identity on the shared scope; log-only, never a metric label.
            identity = (scope.get("state") or {}).get("identity")
            who = {"org_id": str(identity.org_id), "user_id": str(identity.user_id)} if identity else {}
            log_event("http.request", method=scope["method"], path=scope["path"], route=route,
                      status=status, duration_ms=round(duration * 1000, 2), **who)
