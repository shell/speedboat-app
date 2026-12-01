"""Every Prometheus metric the BFF exports, defined in one place.

One list on purpose: it reads side by side with ops/prometheus/rules.yml and the
dashboard. Owners (the chat service, the Parasail hook) record into these; unbounded
labels fall back to OTHER_LABEL.
"""

from collections.abc import Callable, Iterable

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram

# Fallback label value that bounds cardinality for any unbounded label (unknown model, unmatched route).
OTHER_LABEL = "other"


class Metrics:
    def __init__(self, registry: CollectorRegistry):
        self.http_requests = Counter(
            "bff_http_requests_total", "HTTP requests", ["route", "method", "status"], registry=registry
        )
        self.http_duration = Histogram(
            "bff_http_request_duration_seconds", "HTTP request duration", ["route"], registry=registry
        )
        self.upstream_requests = Counter(
            "upstream_requests_total", "Upstream requests", ["endpoint", "status"], registry=registry
        )
        # Parasail's own latency, apart from the BFF's: TTFT includes this plus the wait for the first token.
        self.upstream_duration = Histogram(
            "upstream_request_duration_seconds", "Time for Parasail to respond (chat: headers; models: body)",
            ["endpoint"], buckets=(0.05, 0.1, 0.2, 0.3, 0.5, 0.75, 1, 1.5, 2, 3, 5, 10), registry=registry,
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


def upstream_result_hook(
    metrics: Metrics, endpoints: Iterable[str], statuses: Iterable[str]
) -> Callable[[str, str, float | None], None]:
    """Pre-create upstream_requests_total{endpoint,status} at 0 (so alerts see the first
    401/429/5xx as a 0 -> 1 step) and return the hook that records one upstream result:
    its count, and its response time when there was a response."""
    statuses = tuple(statuses)
    for endpoint in endpoints:
        metrics.upstream_duration.labels(endpoint=endpoint)
        for status in statuses:
            metrics.upstream_requests.labels(endpoint=endpoint, status=status)

    def on_result(endpoint: str, status: str, seconds: float | None) -> None:
        metrics.upstream_requests.labels(endpoint=endpoint, status=status).inc()
        if seconds is not None:
            metrics.upstream_duration.labels(endpoint=endpoint).observe(seconds)

    return on_result
