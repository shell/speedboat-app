import time
from urllib.parse import parse_qs, urlparse

import asyncio
import json

import asyncpg
import httpx
import pytest

from app.auth.sessions import SESSION_COOKIE
from tests.db_fixtures import TABLES
from tests.auth_fixtures import API_KEY, CLIENT_ID, ISSUER, jwks, make_token

pytestmark = pytest.mark.db

STATE_COOKIE = "sb_oauth_state"


class FakeIdp:
    """dev-idp stand-in: the authenticate, organizations and JWKS endpoints."""

    def __init__(self) -> None:
        self.org_id: str | None = "org_acme"
        self.used: set[str] = set()
        self.down = False
        self.authenticate_calls = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("down")
        path = request.url.path
        if path == f"/sso/jwks/{CLIENT_ID}":
            return httpx.Response(200, json=jwks())
        if path == "/user_management/authenticate":
            self.authenticate_calls += 1
            body = json.loads(request.content)
            code = body["code"]
            if code in self.used or code == "bad":
                return httpx.Response(400, json={"error": "invalid_grant"})
            self.used.add(code)
            claims = {"org_id": self.org_id, "exp": int(time.time()) + 300}
            return httpx.Response(
                200,
                json={
                    "user": {"id": "user_alice", "email": "alice@acme.test"},
                    "organization_id": self.org_id,
                    "access_token": make_token(**claims),
                    "refresh_token": "rt-initial-0123456789",
                },
            )
        if path == "/organizations/org_acme":
            assert request.headers["authorization"] == f"Bearer {API_KEY}"
            return httpx.Response(200, json={"id": "org_acme", "name": "Acme"})
        return httpx.Response(404)


@pytest.fixture
def idp() -> FakeIdp:
    return FakeIdp()


@pytest.fixture
def clean_db(migrated_db):
    yield migrated_db

    async def _truncate():
        conn = await asyncpg.connect(migrated_db)
        try:
            await conn.execute(f"TRUNCATE {TABLES} CASCADE")
        finally:
            await conn.close()

    asyncio.run(_truncate())


@pytest.fixture
def client(make_client, idp, clean_db, app_dsn):
    def _make(**overrides):
        c, _ = make_client(
            lambda r: httpx.Response(404),
            identity=None,
            key=None,
            database_url=app_dsn,
            workos_api_base_url="http://idp.test",
            workos_client_id=CLIENT_ID,
            workos_api_key=API_KEY,
            workos_issuer=ISSUER,
            idp_transport=httpx.MockTransport(idp),
            **overrides,
        )
        c.follow_redirects = False
        return c

    return _make


def _login(c) -> str:
    r = c.get("/api/auth/login")
    assert r.status_code == 302
    return parse_qs(urlparse(r.headers["location"]).query)["state"][0]


def _callback(c, code="good", state=None):
    state = state if state is not None else _login(c)
    return c.get("/api/auth/callback", params={"code": code, "state": state})


async def _session_count(owner_dsn: str) -> int:
    conn = await asyncpg.connect(owner_dsn)
    try:
        return await conn.fetchval("SELECT count(*) FROM sessions")
    finally:
        await conn.close()


def test_login_redirects_with_state_cookie(client):
    c = client()
    r = c.get("/api/auth/login")
    assert r.status_code == 302
    loc = urlparse(r.headers["location"])
    q = parse_qs(loc.query)
    assert loc.path == "/user_management/authorize"
    assert q["redirect_uri"] == ["http://testserver/api/auth/callback"]
    assert q["client_id"] == [CLIENT_ID]
    state = q["state"][0]
    assert len(state) >= 43
    set_cookie = r.headers["set-cookie"].lower()
    assert f"{STATE_COOKIE}={state}".lower() in set_cookie
    assert "httponly" in set_cookie
    assert "samesite=lax" in set_cookie
    assert "path=/api/auth" in set_cookie
    assert "max-age=600" in set_cookie


def test_callback_happy_path_sets_session_and_me_works(client):
    c = client()
    r = _callback(c)
    assert r.status_code == 302
    assert r.headers["location"] == "/"
    assert c.cookies.get(SESSION_COOKIE)
    assert not c.cookies.get(STATE_COOKIE)  # cleared
    me = c.get("/api/auth/me")
    assert me.status_code == 200
    body = me.json()
    assert body["user"]["email"] == "alice@acme.test"
    assert body["org"]["name"] == "Acme"
    assert body["role"] == "admin"
    assert set(body["user"]) == {"id", "email"} and set(body["org"]) == {"id", "name"}


def test_callback_state_mismatch_redirects_with_error(client):
    c = client()
    _login(c)
    r = c.get("/api/auth/callback", params={"code": "good", "state": "wrong"})
    assert r.headers["location"] == "/?auth_error=state_mismatch"
    assert not c.cookies.get(SESSION_COOKIE)
    assert not c.cookies.get(STATE_COOKIE)
    # missing state, and missing cookie
    assert c.get("/api/auth/callback", params={"code": "good"}).headers["location"] == "/?auth_error=state_mismatch"
    c2 = client()
    r = c2.get("/api/auth/callback", params={"code": "good", "state": "x"})
    assert r.headers["location"] == "/?auth_error=state_mismatch"


def test_callback_reused_code_redirects_login_failed(client):
    c = client()
    assert _callback(c, code="once").headers["location"] == "/"
    r = _callback(c, code="once")
    assert r.headers["location"] == "/?auth_error=login_failed"


def test_callback_no_org_redirects_no_organization(client, idp, owner_dsn):
    idp.org_id = None
    c = client()
    r = _callback(c)
    assert r.headers["location"] == "/?auth_error=no_organization"
    assert not c.cookies.get(SESSION_COOKIE)
    assert asyncio.run(_session_count(owner_dsn)) == 0


def test_callback_idp_down_redirects_idp_unavailable(client, idp):
    c = client()
    state = _login(c)
    idp.down = True
    r = c.get("/api/auth/callback", params={"code": "good", "state": state})
    assert r.headers["location"] == "/?auth_error=idp_unavailable"
    assert not c.cookies.get(SESSION_COOKIE)


def test_me_without_cookie_is_401_envelope(client):
    r = client().get("/api/auth/me")
    assert r.status_code == 401
    assert r.json()["error"]["type"] == "unauthenticated"


def test_forged_cookie_is_401_envelope(client):
    c = client()
    c.cookies.set(SESSION_COOKIE, "A" * 43)
    r = c.get("/api/auth/me")
    assert r.status_code == 401
    assert r.json()["error"]["type"] == "unauthenticated"


def test_logout_revokes_then_me_is_401(client):
    c = client()
    _callback(c)
    raw = c.cookies.get(SESSION_COOKIE)
    r = c.post("/api/auth/logout")
    assert r.status_code == 204
    assert not c.cookies.get(SESSION_COOKIE)
    c.cookies.set(SESSION_COOKIE, raw)  # replaying the old cookie must not work
    assert c.get("/api/auth/me").status_code == 401


@pytest.mark.parametrize("secure", [False, True])
def test_session_cookie_flags(client, secure):
    c = client(cookie_secure=secure)
    state = _login(c)
    # A Secure state cookie is not replayed over the plain-http test origin; set it as a browser on https would.
    c.cookies.set(STATE_COOKIE, state, path="/api/auth")
    r = c.get("/api/auth/callback", params={"code": "good", "state": state})
    cookies = [h.lower() for h in r.headers.get_list("set-cookie") if h.startswith(SESSION_COOKIE)]
    assert len(cookies) == 1
    sc = cookies[0]
    assert "httponly" in sc and "samesite=lax" in sc and "path=/api" in sc
    assert ("secure" in sc.replace("samesite", "")) is secure
