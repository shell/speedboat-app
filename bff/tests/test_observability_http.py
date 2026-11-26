import json
import re

import pytest
from fastapi.testclient import TestClient
from prometheus_client import CollectorRegistry

from app.main import create_app
from app.obs.logging import JsonFormatter
from app.settings import Settings


@pytest.fixture
def registry():
    return CollectorRegistry()


@pytest.fixture
def client(registry):
    with TestClient(create_app(Settings.from_env({"METRICS_PORT": "0"}), registry=registry)) as c:
        yield c


def test_echoes_valid_request_id(client):
    assert client.get("/healthz", headers={"X-Request-ID": "abcdefgh1234"}).headers["X-Request-ID"] == "abcdefgh1234"


def test_generates_request_id(client):
    assert re.fullmatch(r"[0-9a-f]{32}", client.get("/healthz").headers["X-Request-ID"])


def test_access_log_record(client, caplog):
    client.get("/healthz", headers={"X-Request-ID": "abcdefgh1234"})
    rec = next(r for r in caplog.records if r.getMessage() == "http.request")
    assert rec.fields["route"] == "/healthz" and rec.fields["status"] == 200 and rec.fields["method"] == "GET"
    assert json.loads(JsonFormatter().format(rec))["request_id"] == "abcdefgh1234"


def test_http_metrics(client, registry):
    client.get("/healthz")
    client.get("/healthz")
    client.get("/nope")
    assert registry.get_sample_value("bff_http_requests_total", {"route": "/healthz", "method": "GET", "status": "200"}) == 2
    assert registry.get_sample_value("bff_http_requests_total", {"route": "other", "method": "GET", "status": "404"}) == 1


def test_authorization_never_logged(client, caplog):
    client.get("/healthz", headers={"Authorization": "Bearer secret-token-xyz"})
    assert all("secret-token-xyz" not in JsonFormatter().format(r) for r in caplog.records)


def test_error_envelope_carries_real_request_id(client):
    r = client.get("/nope")
    assert r.json()["error"]["request_id"] == r.headers["X-Request-ID"]
