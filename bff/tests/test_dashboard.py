from urllib.parse import parse_qs, urlparse

from app.dashboard import PANELS, build_dashboard_url


def test_dashboard_url_panels():
    url = build_dashboard_url("http://localhost:9091")
    assert url.startswith("http://localhost:9091/graph?")
    q = parse_qs(urlparse(url).query)
    assert [q[f"g{i}.expr"][0] for i in range(6)] == [expr for _, expr in PANELS]
    assert all(q[f"g{i}.tab"] == ["0"] and q[f"g{i}.range_input"] == ["15m"] for i in range(6))


def test_dashboard_url_strips_trailing_slash():
    assert build_dashboard_url("http://x:9/").startswith("http://x:9/graph?")
