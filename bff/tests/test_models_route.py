import httpx

from conftest import MODEL_70B

BODY = {"object": "list", "data": [MODEL_70B]}


def ok(request):
    return httpx.Response(200, json=BODY)


def test_models_passthrough(make_client):
    client, _ = make_client(ok)
    r = client.get("/api/models")
    assert r.status_code == 200 and r.json() == BODY


def test_injects_server_key_and_drops_client_auth(make_client):
    seen = []
    client, _ = make_client(lambda req: (seen.append(req), ok(req))[1])
    client.get("/api/models", headers={"Authorization": "Bearer psk-evil-x"})
    assert seen[0].headers["authorization"] == "Bearer psk-test-secret"


def test_forwards_request_id_upstream(make_client):
    seen = []
    client, _ = make_client(lambda req: (seen.append(req), ok(req))[1])
    client.get("/api/models", headers={"X-Request-ID": "req12345abc"})
    assert seen[0].headers["x-request-id"] == "req12345abc"


def test_base_url_path_prefix_preserved(make_client):
    seen = []
    client, _ = make_client(
        lambda req: (seen.append(req), ok(req))[1],
        parasail_base_url="http://upstream.test/api/v1/openai",
    )
    client.get("/api/models")
    assert seen[0].url.path == "/api/v1/openai/v1/models"


def test_upstream_429_normalized(make_client):
    client, _ = make_client(lambda req: httpx.Response(429, json={"error": {"message": "s"}}))
    r = client.get("/api/models")
    assert r.status_code == 429
    assert r.json()["error"]["type"] == "rate_limited" and r.json()["error"]["retryable"] is True
    assert r.json()["error"]["request_id"] == r.headers["X-Request-ID"]


def _boom(request):
    raise httpx.ConnectError("nope")


def test_connect_error_is_504(make_client):
    client, _ = make_client(_boom)
    r = client.get("/api/models")
    assert r.status_code == 504 and r.json()["error"]["type"] == "upstream_unreachable"


def test_upstream_metric(make_client):
    client, registry = make_client(lambda req: httpx.Response(429, json={}))
    client.get("/api/models")
    assert registry.get_sample_value("upstream_requests_total", {"endpoint": "models", "status": "429"}) == 1


def test_upstream_metric_transport_error(make_client):
    client, registry = make_client(_boom)
    client.get("/api/models")
    assert registry.get_sample_value("upstream_requests_total", {"endpoint": "models", "status": "error"}) == 1
