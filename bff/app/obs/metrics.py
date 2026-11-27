from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram

UPSTREAM_ENDPOINTS = ("models", "chat")
UPSTREAM_STATUSES = ("200", "401", "403", "404", "429", "500", "502", "503", "504", "error")

STREAM_OUTCOMES = ("completed", "client_aborted", "upstream_dropped", "upstream_error")

KNOWN_ROUTES = {"/api/models", "/api/chat/completions", "/api/config", "/healthz"}


def route_label(path: str) -> str:
    return path if path in KNOWN_ROUTES else "other"


class Metrics:
    def __init__(self, registry: CollectorRegistry):
        self.registry = registry
        self.http_requests = Counter(
            "bff_http_requests_total", "HTTP requests", ["route", "method", "status"], registry=registry
        )
        self.http_duration = Histogram(
            "bff_http_request_duration_seconds", "HTTP request duration", ["route"], registry=registry
        )
        self.upstream_requests = Counter(
            "upstream_requests_total", "Upstream requests", ["endpoint", "status"], registry=registry
        )
        self.llm_ttft = Histogram(
            "llm_ttft_seconds", "Time to first token", ["model"],
            buckets=(0.05, 0.1, 0.2, 0.3, 0.5, 0.75, 1, 1.5, 2, 3, 5, 10), registry=registry,
        )
        self.llm_stream_duration = Histogram(
            "llm_stream_duration_seconds", "Stream duration", ["model"],
            buckets=(0.5, 1, 2, 3, 5, 10, 20, 30, 60, 120), registry=registry,
        )
        self.llm_stream_outcomes = Counter(
            "llm_stream_outcomes_total", "Stream outcomes", ["model", "outcome"], registry=registry
        )
        self.llm_tokens = Counter("llm_tokens_total", "Tokens", ["model", "kind"], registry=registry)
        self.llm_cost = Counter("llm_cost_usd_total", "Cost in USD", ["model"], registry=registry)
        self.llm_active_streams = Gauge("llm_active_streams", "Active streams", registry=registry)
        # Pre-create the upstream status series at 0 so increase()/rate() see the
        # first 401/429/5xx as a 0 -> 1 step instead of a series appearing at 1.
        for endpoint in UPSTREAM_ENDPOINTS:
            for status in UPSTREAM_STATUSES:
                self.upstream_requests.labels(endpoint=endpoint, status=status)
        self.init_model_series("other")

    def init_model_series(self, model: str) -> None:
        """Pre-create a model's outcome series at 0 (same first-sample reason as above)."""
        for outcome in STREAM_OUTCOMES:
            self.llm_stream_outcomes.labels(model, outcome)
