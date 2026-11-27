import dataclasses
import json
import re
import socket
import urllib.request

import httpx
import pytest
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient
from prometheus_client import CollectorRegistry

from app.main import create_app
from app.obs.logging import JsonFormatter
from app.settings import Settings
from conftest import ALICE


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


def test_access_log_has_org_id(make_client, caplog):
    client, registry = make_client(lambda r: httpx.Response(200, json={"data": []}))
    client.get("/api/models")
    rec = next(r for r in caplog.records if r.getMessage() == "http.request")
    assert rec.fields["org_id"] == str(ALICE.org_id) and rec.fields["user_id"] == str(ALICE.user_id)
    # identity is a log field only, never a metric label
    for metric in registry.collect():
        for sample in metric.samples:
            assert "org_id" not in sample.labels and "user_id" not in sample.labels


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


def test_unhandled_exception_500_has_header_envelope_and_is_counted_once(registry, caplog):
    app = create_app(Settings.from_env({"METRICS_PORT": "0"}), registry=registry)

    @app.get("/boom")
    async def boom():
        raise RuntimeError("kaboom")

    with TestClient(app, raise_server_exceptions=False) as c:
        r = c.get("/boom", headers={"X-Request-ID": "abcdefgh1234"})
    assert r.status_code == 500
    assert r.headers["X-Request-ID"] == "abcdefgh1234"
    assert r.json()["error"]["type"] == "internal_error"
    assert r.json()["error"]["request_id"] == "abcdefgh1234"
    assert registry.get_sample_value("bff_http_requests_total", {"route": "/boom", "method": "GET", "status": "500"}) == 1
    assert len([x for x in caplog.records if x.getMessage() == "http.request"]) == 1
    unhandled = [x for x in caplog.records if x.getMessage() == "http.unhandled_exception"]
    assert len(unhandled) == 1 and unhandled[0].exc_info is not None
    assert "kaboom" in JsonFormatter().format(unhandled[0])


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_metrics_server_serves_and_releases_port(registry):
    port = _free_port()
    settings = dataclasses.replace(Settings.from_env({"METRICS_PORT": "0"}), metrics_port=port)
    with TestClient(create_app(settings, registry=registry)) as c:
        c.get("/healthz")
        body = urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics").read().decode()
        assert "bff_http_requests_total" in body
    # SO_REUSEADDR ignores TIME_WAIT from the scrape; it still fails if a listener remains.
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", port))


def test_failure_after_response_started_propagates_and_keeps_status(registry, caplog):
    app = create_app(Settings.from_env({"METRICS_PORT": "0"}), registry=registry)

    @app.get("/midstream")
    async def midstream():
        async def gen():
            yield b"chunk"
            raise RuntimeError("mid-stream failure")

        return StreamingResponse(gen())

    with TestClient(app) as c:
        with pytest.raises(RuntimeError, match="mid-stream failure"):
            c.get("/midstream")
    assert registry.get_sample_value("bff_http_requests_total", {"route": "/midstream", "method": "GET", "status": "200"}) == 1
    assert registry.get_sample_value("bff_http_requests_total", {"route": "/midstream", "method": "GET", "status": "500"}) is None
    recs = [r for r in caplog.records if r.getMessage() == "http.request"]
    assert len(recs) == 1 and recs[0].fields["status"] == 200
