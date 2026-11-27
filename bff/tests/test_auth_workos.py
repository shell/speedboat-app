import dataclasses
import json
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from app.auth.workos import AuthResult, IdpError, WorkOSClient
from conftest import BASE_SETTINGS
from tests.auth_fixtures import API_BASE, API_KEY, CLIENT_ID

pytestmark = pytest.mark.anyio

SETTINGS = dataclasses.replace(
    BASE_SETTINGS,
    workos_api_base_url=API_BASE,
    workos_authorize_base_url="http://browser-idp.test",
    workos_client_id=CLIENT_ID,
    workos_api_key=API_KEY,
)

AUTH_OK = {
    "user": {"id": "user_alice", "email": "alice@acme.test", "first_name": "A", "last_name": "L"},
    "organization_id": "org_acme",
    "access_token": "at-123",
    "refresh_token": "rt-secret-456",
}


def _client(handler) -> WorkOSClient:
    return WorkOSClient.create(SETTINGS, transport=httpx.MockTransport(handler))


async def test_authenticate_code_parses_result():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json=AUTH_OK)

    idp = _client(handler)
    try:
        result = await idp.authenticate_code("code-1")
    finally:
        await idp.aclose()
    assert result == AuthResult(
        user_ext_id="user_alice",
        email="alice@acme.test",
        org_ext_id="org_acme",
        access_token="at-123",
        refresh_token="rt-secret-456",
    )
    assert seen["path"] == "/user_management/authenticate"
    assert seen["body"] == {
        "client_id": CLIENT_ID,
        "client_secret": API_KEY,
        "grant_type": "authorization_code",
        "code": "code-1",
    }
    assert "rt-secret-456" not in repr(result) and "at-123" not in repr(result)


async def test_authenticate_refresh_sends_refresh_grant():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={**AUTH_OK, "organization_id": None})

    idp = _client(handler)
    try:
        result = await idp.authenticate_refresh("rt-old")
    finally:
        await idp.aclose()
    assert seen["body"]["grant_type"] == "refresh_token" and seen["body"]["refresh_token"] == "rt-old"
    assert result.org_ext_id is None


async def test_invalid_grant_maps_to_idp_error():
    idp = _client(lambda r: httpx.Response(400, json={"error": "invalid_grant", "error_description": "x"}))
    try:
        with pytest.raises(IdpError) as ei:
            await idp.authenticate_refresh("rt-dead")
    finally:
        await idp.aclose()
    assert ei.value.kind == "invalid_grant"
    assert "rt-dead" not in str(ei.value)


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(500),
        httpx.Response(503, text="down"),
        httpx.Response(200, text="not json"),
    ],
)
async def test_server_errors_are_unavailable(response):
    idp = _client(lambda r: response)
    try:
        with pytest.raises(IdpError) as ei:
            await idp.authenticate_code("c")
    finally:
        await idp.aclose()
    assert ei.value.kind == "unavailable"


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(401, json={"error": "invalid_client"}),
        httpx.Response(403, text="forbidden"),
        httpx.Response(404),
        httpx.Response(400, json={"error": "invalid_request"}),
    ],
)
async def test_idp_4xx_is_misconfigured_not_outage(response):
    idp = _client(lambda r: response)
    try:
        with pytest.raises(IdpError) as ei:
            await idp.authenticate_code("c")
    finally:
        await idp.aclose()
    assert ei.value.kind == "misconfigured"
    assert "HTTP 4" in str(ei.value)


@pytest.mark.parametrize("field", ["code", "error"])
async def test_organization_selection_required(field):
    idp = _client(lambda r: httpx.Response(400, json={field: "organization_selection_required", "pending_authentication_token": "pat-secret"}))
    try:
        with pytest.raises(IdpError) as ei:
            await idp.authenticate_code("c")
    finally:
        await idp.aclose()
    assert ei.value.kind == "org_selection_required"
    assert "pat-secret" not in str(ei.value)


async def test_transport_error_is_unavailable():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    idp = _client(handler)
    try:
        with pytest.raises(IdpError) as ei:
            await idp.authenticate_code("c")
    finally:
        await idp.aclose()
    assert ei.value.kind == "unavailable"


async def test_get_organization_name_uses_api_key():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(200, json={"id": "org_acme", "name": "Acme"})

    idp = _client(handler)
    try:
        assert await idp.get_organization_name("org_acme") == "Acme"
    finally:
        await idp.aclose()
    assert seen == {"path": "/organizations/org_acme", "auth": f"Bearer {API_KEY}"}


def test_authorize_url_has_client_state_redirect():
    idp = WorkOSClient.create(SETTINGS, transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    url = idp.authorize_url("st-1", "http://localhost:8080/api/auth/callback")
    parts = urlsplit(url)
    assert f"{parts.scheme}://{parts.netloc}" == "http://browser-idp.test"
    assert parts.path == "/user_management/authorize"
    assert parse_qs(parts.query) == {
        "client_id": [CLIENT_ID],
        "redirect_uri": ["http://localhost:8080/api/auth/callback"],
        "response_type": ["code"],
        "state": ["st-1"],
        "provider": ["authkit"],
    }
