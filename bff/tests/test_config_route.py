import httpx

from app.obs.dashboard import build_dashboard_url, parasail_panels, service_panels
from app.routes.chat import CHAT_COMPLETIONS_ROUTE


def handler(request: httpx.Request) -> httpx.Response:
    return httpx.Response(500)


def test_config_with_dashboard(make_client):
    client, _ = make_client(handler, prometheus_public_url="http://localhost:9091", faults_enabled=True)
    r = client.get("/api/config")
    assert r.status_code == 200
    assert r.json() == {
        "faults_enabled": True,
        "dashboard_url": build_dashboard_url("http://localhost:9091", service_panels(CHAT_COMPLETIONS_ROUTE)),
        "parasail_dashboard_url": build_dashboard_url("http://localhost:9091", parasail_panels()),
    }
    assert "route%3D%22%2Fapi%2Fchat%2Fcompletions%22" in r.json()["dashboard_url"]


def test_config_without_dashboard(make_client):
    client, _ = make_client(handler)
    assert client.get("/api/config").json() == {
        "faults_enabled": False,
        "dashboard_url": None,
        "parasail_dashboard_url": None,
    }
