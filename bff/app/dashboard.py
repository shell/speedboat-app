from __future__ import annotations

import os
from urllib.parse import urlencode

PANELS: list[tuple[str, str]] = [
    ("Chat requests/s by status", 'sum by (status) (rate(bff_http_requests_total{route="/api/chat/completions"}[1m]))'),
    ("Upstream error ratio", "job:upstream_error_ratio:rate5m"),
    ("TTFT p50 / p95 (s)", '{__name__=~"model:llm_ttft_seconds:p(50|95)_5m"}'),
    ("Stream outcomes/s", "sum by (outcome) (rate(llm_stream_outcomes_total[5m]))"),
    ("Active streams", "llm_active_streams"),
    ("Spend USD/min", "sum(rate(llm_cost_usd_total[5m])) * 60"),
]


def build_dashboard_url(
    base_url: str, panels: list[tuple[str, str]] = PANELS, range_input: str = "15m"
) -> str:
    params: list[tuple[str, str]] = []
    for i, (_, expr) in enumerate(panels):
        params += [(f"g{i}.expr", expr), (f"g{i}.tab", "0"), (f"g{i}.range_input", range_input)]
    return f"{base_url.rstrip('/')}/graph?{urlencode(params)}"


if __name__ == "__main__":
    print(build_dashboard_url(os.environ.get("PROMETHEUS_PUBLIC_URL") or "http://localhost:9091"))
