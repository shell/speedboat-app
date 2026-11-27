from urllib.parse import parse_qs, urlparse

from app.obs.dashboard import build_dashboard_url, panels

ROUTE = "/api/chat/completions"


def test_dashboard_url_panels():
    url = build_dashboard_url("http://localhost:9091", chat_route=ROUTE)
    assert url.startswith("http://localhost:9091/graph?")
    q = parse_qs(urlparse(url).query)
    assert [q[f"g{i}.expr"][0] for i in range(6)] == [expr for _, expr in panels(ROUTE)]
    assert all(q[f"g{i}.tab"] == ["0"] and q[f"g{i}.range_input"] == ["15m"] for i in range(6))


def test_dashboard_url_strips_trailing_slash():
    assert build_dashboard_url("http://x:9/", chat_route=ROUTE).startswith("http://x:9/graph?")


def test_first_panel_uses_given_chat_route():
    assert 'route="/some/other"' in panels("/some/other")[0][1]
