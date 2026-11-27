import re
from html import unescape
from urllib.parse import parse_qs, urlparse

import jwt
import pytest
from fastapi.testclient import TestClient


import main

CB = "http://localhost:8080/api/auth/callback"
SECRET = "sk_dev_secret"


@pytest.fixture
def client():
    with TestClient(main.create_app(), follow_redirects=False) as c:
        yield c


def pick(client, user_id, state="st1"):
    r = client.get(
        "/user_management/authorize",
        params={"client_id": "client_dev", "redirect_uri": CB, "response_type": "code",
                "state": state, "provider": "authkit"},
    )
    assert r.status_code == 200
    href = next(unescape(h) for h in re.findall(r'href="([^"]+)"', r.text) if user_id in h)
    r = client.get(href)
    assert r.status_code == 302
    q = parse_qs(urlparse(r.headers["location"]).query)
    assert q["state"] == [state]
    return q["code"][0], r.headers["location"]


def auth(client, **body):
    base = {"client_id": "client_dev", "client_secret": SECRET}
    return client.post("/user_management/authenticate", json={**base, **body})


def login(client, user_id):
    code, _ = pick(client, user_id)
    r = auth(client, grant_type="authorization_code", code=code)
    assert r.status_code == 200, r.text
    return r.json()


def test_authorize_rejects_unknown_redirect_uri(client):
    r = client.get(
        "/user_management/authorize",
        params={"client_id": "client_dev", "redirect_uri": "http://evil.test/cb",
                "response_type": "code", "state": "x", "provider": "authkit"},
    )
    assert r.status_code == 400


def test_code_flow_returns_tokens_with_org_claims(client):
    _, location = pick(client, "user_alice")
    assert location.startswith(CB + "?")
    body = login(client, "user_alice")
    assert body["organization_id"] == "org_acme"
    assert body["user"] == {"id": "user_alice", "email": "alice@acme.test",
                            "first_name": "Alice", "last_name": "Anderson"}
    jwks = client.get("/sso/jwks/client_dev").json()
    key_data = jwks["keys"][0]
    assert key_data["kid"]
    token = body["access_token"]
    assert jwt.get_unverified_header(token)["kid"] == key_data["kid"]
    key = jwt.PyJWK(key_data).key
    claims = jwt.decode(token, key, algorithms=["RS256"],
                        issuer="http://dev-idp:8081/user_management/client_dev")
    assert claims["org_id"] == "org_acme"
    assert claims["role"] == "admin"
    assert claims["sub"] == "user_alice"
    assert claims["sid"]
    assert claims["exp"] - claims["iat"] == 300


def test_code_is_single_use(client):
    code, _ = pick(client, "user_alice")
    assert auth(client, grant_type="authorization_code", code=code).status_code == 200
    r = auth(client, grant_type="authorization_code", code=code)
    assert r.status_code == 400
    assert r.json()["error"] == "invalid_grant"


def test_wrong_client_secret_is_401(client):
    r = client.post("/user_management/authenticate",
                    json={"client_id": "client_dev", "client_secret": "nope",
                          "grant_type": "authorization_code", "code": "x"})
    assert r.status_code == 401


def test_refresh_rotates_and_old_token_fails(client):
    first = login(client, "user_bob")
    r = auth(client, grant_type="refresh_token", refresh_token=first["refresh_token"])
    assert r.status_code == 200
    second = r.json()
    assert second["refresh_token"] != first["refresh_token"]
    assert second["organization_id"] == "org_acme"
    old = auth(client, grant_type="refresh_token", refresh_token=first["refresh_token"])
    assert old.status_code == 400
    assert old.json()["error"] == "invalid_grant"
    assert auth(client, grant_type="refresh_token",
                refresh_token=second["refresh_token"]).status_code == 200


def test_dev_revoke_kills_refresh(client):
    body = login(client, "user_carol")
    assert client.post("/dev/revoke", params={"email": "carol@globex.test"}).status_code == 200
    r = auth(client, grant_type="refresh_token", refresh_token=body["refresh_token"])
    assert r.status_code == 400
    assert r.json()["error"] == "invalid_grant"


def test_user_without_org_gets_null_organization(client):
    body = login(client, "user_nora")
    assert body["organization_id"] is None
    assert body["user"]["email"] == "nora@none.test"
    claims = jwt.decode(body["access_token"], options={"verify_signature": False})
    assert "org_id" not in claims


def test_get_organization_requires_secret(client):
    assert client.get("/organizations/org_acme").status_code == 401
    r = client.get("/organizations/org_acme", headers={"Authorization": f"Bearer {SECRET}"})
    assert r.status_code == 200
    assert r.json() == {"id": "org_acme", "name": "Acme"}


def test_healthz(client):
    assert client.get("/healthz").status_code == 200


def test_non_ascii_secret_is_401_not_500(client):
    r = client.post("/user_management/authenticate",
                    json={"client_id": "client_dev", "client_secret": "sécret\u2603",
                          "grant_type": "authorization_code", "code": "x"})
    assert r.status_code == 401
    r = client.get("/organizations/org_acme", headers={"Authorization": "Bearer sécret".encode()})
    assert r.status_code == 401


def test_expired_code_is_rejected(client, monkeypatch):
    code, _ = pick(client, "user_alice")
    real = main.time.time()
    monkeypatch.setattr(main.time, "time", lambda: real + main.CODE_TTL + 1)
    r = auth(client, grant_type="authorization_code", code=code)
    assert r.status_code == 400
    assert r.json()["error"] == "invalid_grant"


def test_lone_surrogate_secret_is_401(client):
    r = client.post("/user_management/authenticate",
                    content='{"client_id":"client_dev","client_secret":"\\ud800",'
                            '"grant_type":"authorization_code","code":"x"}',
                    headers={"content-type": "application/json"})
    assert r.status_code == 401
