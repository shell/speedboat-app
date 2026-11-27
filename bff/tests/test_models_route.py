import httpx

from conftest import MODEL_70B

BODY = {"object": "list", "data": [MODEL_70B]}


def ok(request):
    return httpx.Response(200, json=BODY)


def test_models_passthrough(make_client):
    client, _ = make_client(ok)
    r = client.get("/api/models")
    assert r.status_code == 200 and r.json() == BODY


def test_models_requires_identity(make_client):
    client, _ = make_client(ok, identity=None)
    r = client.get("/api/models")
    assert r.status_code == 401 and r.json()["error"]["type"] == "unauthenticated"


def test_models_without_key_is_org_key_missing(make_client):
    # DB-free: a fake key service stands in for Postgres (the DB-backed path is in test_org_key_routes).
    class NoKey:
        async def active_secret(self, identity):
            return None

    client, _ = make_client(ok, key=None)
    client.app.state.org_keys = NoKey()
    r = client.get("/api/models")
    assert r.status_code == 409 and r.json()["error"]["type"] == "org_key_missing"


def test_injects_org_key_and_drops_client_auth(make_client):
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


def test_upstream_status_series_exist_at_zero_from_start(make_client):
    _, registry = make_client(ok)
    for endpoint in ("models", "chat"):
        for status in ("200", "401", "403", "404", "429", "500", "502", "503", "504", "error"):
            assert registry.get_sample_value(
                "upstream_requests_total", {"endpoint": endpoint, "status": status}
            ) == 0.0


def test_models_body_without_data_list_is_502(make_client):
    client, _ = make_client(lambda req: httpx.Response(200, json={"object": "list"}))
    r = client.get("/api/models")
    assert r.status_code == 502
    err = r.json()["error"]
    assert err["type"] == "upstream_unavailable" and err["retryable"] is True
    assert err["request_id"] == r.headers["X-Request-ID"]


def test_models_non_json_200_is_502(make_client):
    client, _ = make_client(lambda req: httpx.Response(200, text="<html>"))
    r = client.get("/api/models")
    assert r.status_code == 502 and r.json()["error"]["type"] == "upstream_unavailable"


def test_stream_outcome_series_exist_at_zero_for_catalog_models(make_client):
    client, registry = make_client(ok)
    g = registry.get_sample_value
    for outcome in ("completed", "client_aborted", "upstream_dropped", "upstream_error"):
        assert g("llm_stream_outcomes_total", {"model": "other", "outcome": outcome}) == 0.0
    assert g("llm_stream_outcomes_total", {"model": MODEL_70B["id"], "outcome": "upstream_dropped"}) is None
    client.get("/api/models")
    for outcome in ("completed", "client_aborted", "upstream_dropped", "upstream_error"):
        assert g("llm_stream_outcomes_total", {"model": MODEL_70B["id"], "outcome": outcome}) == 0.0
