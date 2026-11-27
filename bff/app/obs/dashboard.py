"""The "dashboard": one Prometheus /graph link that opens six query panels.

Prometheus's own query page stands in for Grafana. Some panels use recording rules
from ops/prometheus/rules.yml. Run `python -m app.obs.dashboard` to print the link.
"""

from __future__ import annotations

import os
from urllib.parse import urlencode

# The compose-published Prometheus, for running the CLI on a dev machine.
LOCAL_PROMETHEUS_URL = "http://localhost:9091"


def panels(chat_route: str) -> list[tuple[str, str]]:
    return [
        ("Chat requests/s by status", f'sum by (status) (rate(bff_http_requests_total{{route="{chat_route}"}}[1m]))'),
        ("Upstream error ratio", "job:upstream_error_ratio:rate5m"),
        ("TTFT p50 / p95 (s)", '{__name__=~"model:llm_ttft_seconds:p(50|95)_5m"}'),
        ("Stream outcomes/s", "sum by (outcome) (rate(llm_stream_outcomes_total[5m]))"),
        ("Active streams", "llm_active_streams"),
        ("Spend USD/min", "sum(rate(llm_cost_usd_total[5m])) * 60"),
    ]


def build_dashboard_url(base_url: str, *, chat_route: str, range_input: str = "15m") -> str:
    params: list[tuple[str, str]] = []
    for i, (_, expr) in enumerate(panels(chat_route)):
        params += [(f"g{i}.expr", expr), (f"g{i}.tab", "0"), (f"g{i}.range_input", range_input)]
    return f"{base_url.rstrip('/')}/graph?{urlencode(params)}"


if __name__ == "__main__":
    from app.routes.chat import CHAT_COMPLETIONS_ROUTE
    from app.settings import Settings

    base = Settings.from_env(os.environ).prometheus_public_url or LOCAL_PROMETHEUS_URL
    print(build_dashboard_url(base, chat_route=CHAT_COMPLETIONS_ROUTE))
