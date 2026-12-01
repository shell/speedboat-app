import re
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

from app.obs.dashboard import build_dashboard_url, parasail_panels, service_panels

ROUTE = "/api/chat/completions"
RULES = Path(__file__).resolve().parents[2] / "ops" / "prometheus" / "rules.yml"


@pytest.mark.parametrize("panels", [service_panels(ROUTE), parasail_panels()])
def test_dashboard_url_carries_every_panel(panels):
    url = build_dashboard_url("http://localhost:9091", panels)
    assert url.startswith("http://localhost:9091/graph?")
    q = parse_qs(urlparse(url).query)
    n = len(panels)
    assert [q[f"g{i}.expr"][0] for i in range(n)] == [expr for _, expr in panels]
    assert all(q[f"g{i}.tab"] == ["0"] and q[f"g{i}.range_input"] == ["15m"] for i in range(n))
    assert f"g{n}.expr" not in q


def test_dashboard_url_strips_trailing_slash():
    assert build_dashboard_url("http://x:9/", parasail_panels()).startswith("http://x:9/graph?")


def test_first_service_panel_uses_given_chat_route():
    assert 'route="/some/other"' in service_panels("/some/other")[0][1]


def test_every_recording_rule_a_panel_names_exists():
    """A renamed or deleted rule would leave a panel silently empty."""
    recorded = set(re.findall(r"^\s*- record: (\S+)$", RULES.read_text(), flags=re.M))
    for title, expr in service_panels(ROUTE) + parasail_panels():
        for pattern in re.findall(r'__name__=~"([^"]+)"', expr):
            assert any(re.fullmatch(pattern, r) for r in recorded), (title, pattern)
        for name in re.findall(r"\b[a-z_]+:[a-z0-9_]+:[a-z0-9_]+\b", re.sub(r'__name__=~"[^"]+"', "", expr)):
            assert name in recorded, (title, name)
