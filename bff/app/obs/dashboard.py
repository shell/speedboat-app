"""The "dashboards": Prometheus /graph links that each open a set of query panels.

Prometheus's own query page stands in for Grafana. It has no panel titles, so most panels
query a recording rule (ops/prometheus/rules.yml) whose name says what it shows.
Run `python -m app.obs.dashboard` to print both links.
"""

from __future__ import annotations

import os
from urllib.parse import urlencode

# The compose-published Prometheus, for running the CLI on a dev machine.
LOCAL_PROMETHEUS_URL = "http://localhost:9091"

Panel = tuple[str, str]  # (title for humans and tests, PromQL expression)


def service_panels(chat_route: str) -> list[Panel]:
    """Is the playground healthy: traffic, errors, latency, stream outcomes, load, spend."""
    return [
        ("Chat requests/s by status", f'sum by (status) (rate(bff_http_requests_total{{route="{chat_route}"}}[1m]))'),
        ("Upstream error ratio", "job:upstream_error_ratio:rate5m"),
        ("TTFT p50 / p95 (s)", '{__name__=~"model:llm_ttft_seconds:p(50|95)_5m"}'),
        ("Stream outcomes/s", "sum by (outcome) (rate(llm_stream_outcomes_total[5m]))"),
        ("Active streams", "llm_active_streams"),
        ("Spend USD/min", "sum(rate(llm_cost_usd_total[5m])) * 60"),
    ]


def parasail_panels() -> list[Panel]:
    """How Parasail is serving us, per endpoint and per model: calls, latency, throughput, cost."""
    return [
        # "> 0": every endpoint x status series is pre-created at 0 for the alerts; plot only those with traffic.
        ("Calls to Parasail/s by endpoint and status", "endpoint_status:upstream_requests:rate1m > 0"),
        ("Parasail response time p50 / p95 (s)", '{__name__=~"endpoint:upstream_request_duration_seconds:p(50|95)_5m"}'),
        ("Streams/s by model", "model:llm_streams:rate5m"),
        ("Stream success ratio by model", "model:llm_stream_success_ratio:rate5m"),
        ("TTFT p95 by model (s)", "model:llm_ttft_seconds:p95_5m"),
        ("Output tokens/s by model", "model:llm_output_tokens_per_second:rate5m"),
        ("Generation speed, tokens/s per stream, by model", "model:llm_generation_tokens_per_second:rate5m"),
        ("Spend USD/hour by model", "model:llm_cost_usd_per_hour:rate5m"),
        ("Cost USD per answer", "job:llm_cost_usd_per_answer:rate5m"),
    ]


def build_dashboard_url(base_url: str, panels: list[Panel], *, range_input: str = "15m") -> str:
    params: list[tuple[str, str]] = []
    for i, (_, expr) in enumerate(panels):
        params += [(f"g{i}.expr", expr), (f"g{i}.tab", "0"), (f"g{i}.range_input", range_input)]
    return f"{base_url.rstrip('/')}/graph?{urlencode(params)}"


if __name__ == "__main__":
    from app.routes.chat import CHAT_COMPLETIONS_ROUTE
    from app.settings import Settings

    base = Settings.from_env(os.environ).prometheus_public_url or LOCAL_PROMETHEUS_URL
    print("Service health:", build_dashboard_url(base, service_panels(CHAT_COMPLETIONS_ROUTE)))
    print("Parasail usage:", build_dashboard_url(base, parasail_panels()))
