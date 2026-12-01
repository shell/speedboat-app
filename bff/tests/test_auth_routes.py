import asyncio
import logging

import asyncpg
import httpx
import pytest

from app.auth.passwords import hash_password
from app.auth.sessions import SESSION_COOKIE
from tests.db_fixtures import TABLES

pytestmark = pytest.mark.db

PASSWORD = "right-password"


async def _exec(dsn: str, sql: str, *args):
    conn = await asyncpg.connect(dsn)
    try:
        return await conn.fetchval(sql, *args)
    finally:
        await conn.close()


@pytest.fixture
def users(migrated_db):
    """alice (Acme admin), and nora (no org). Same password."""

    async def seed():
        conn = await asyncpg.connect(migrated_db)
        try:
            h = hash_password(PASSWORD)
            org = await conn.fetchval("INSERT INTO orgs (name) VALUES ('Acme') RETURNING id")
            alice = await conn.fetchval(
                "INSERT INTO users (email, password_hash) VALUES ('alice@acme.test', $1) RETURNING id", h
            )
            await conn.execute("INSERT INTO memberships (org_id, user_id, role) VALUES ($1, $2, 'admin')", org, alice)
            await conn.execute("INSERT INTO users (email, password_hash) VALUES ('nora@none.test', $1)", h)
            await conn.execute("INSERT INTO users (email) VALUES ('nopass@acme.test')")
        finally:
            await conn.close()

    asyncio.run(seed())
    yield migrated_db
    asyncio.run(_exec(migrated_db, f"TRUNCATE {TABLES} CASCADE"))


@pytest.fixture
def client(make_client, users, app_dsn):
    def _make(**overrides):
        c, _ = make_client(lambda r: httpx.Response(404), identity=None, key=None, database_url=app_dsn, **overrides)
        return c

    return _make


def _login(c, email="alice@acme.test", password=PASSWORD):
    return c.post("/api/auth/login", json={"email": email, "password": password})


def _sessions(dsn) -> int:
    return asyncio.run(_exec(dsn, "SELECT count(*) FROM sessions"))


def test_login_sets_session_and_me_works(client):
    c = client()
    r = _login(c)
    assert r.status_code == 200
    assert r.json() == c.get("/api/auth/me").json()
    me = r.json()
    assert me["user"]["email"] == "alice@acme.test" and me["org"]["name"] == "Acme" and me["role"] == "admin"


def test_email_is_case_insensitive(client):
    assert _login(client(), email="  Alice@ACME.test ").status_code == 200


@pytest.mark.parametrize(
    "email,password",
    [("alice@acme.test", "wrong"), ("nobody@acme.test", PASSWORD), ("nopass@acme.test", PASSWORD)],
)
def test_bad_credentials_are_one_generic_401(client, users, email, password):
    r = _login(client(), email=email, password=password)
    assert r.status_code == 401
    assert r.json()["error"]["type"] == "unauthenticated"
    assert r.json()["error"]["message"] == "Invalid email or password."
    assert SESSION_COOKIE not in r.cookies
    assert _sessions(users) == 0


def test_user_without_org_is_refused_after_the_password_check(client, users):
    r = _login(client(), email="nora@none.test")
    assert r.status_code == 403 and r.json()["error"]["type"] == "forbidden"
    assert _sessions(users) == 0
    # A wrong password for the same account says nothing about the org.
    assert _login(client(), email="nora@none.test", password="wrong").status_code == 401


def test_login_never_logs_the_password(client, caplog):
    with caplog.at_level(logging.INFO):
        _login(client(), password="wrong-and-secret")
        _login(client())
    assert "wrong-and-secret" not in caplog.text and PASSWORD not in caplog.text


@pytest.mark.parametrize("origin", [None, "http://evil.test"])
def test_login_requires_matching_origin(client, users, origin):
    c = client()
    c.headers.pop("Origin", None)
    r = c.post(
        "/api/auth/login",
        json={"email": "alice@acme.test", "password": PASSWORD},
        headers={"Origin": origin} if origin else {},
    )
    assert r.status_code == 403 and r.json()["error"]["type"] == "forbidden"
    assert _sessions(users) == 0


def test_login_again_revokes_the_previous_session(client, users):
    c = client()
    _login(c)
    _login(c)  # the old cookie is still sent
    assert _sessions(users) == 1


def test_me_without_cookie_is_401_envelope(client):
    r = client().get("/api/auth/me")
    assert r.status_code == 401
    assert r.json()["error"]["type"] == "unauthenticated"


def test_forged_cookie_is_401_envelope(client):
    c = client()
    c.cookies.set(SESSION_COOKIE, "A" * 43)
    assert c.get("/api/auth/me").status_code == 401


def test_logout_revokes_then_me_is_401(client, users):
    c = client()
    _login(c)
    raw = c.cookies.get(SESSION_COOKIE)
    assert c.post("/api/auth/logout").status_code == 204
    assert not c.cookies.get(SESSION_COOKIE)
    assert _sessions(users) == 0
    c.cookies.set(SESSION_COOKIE, raw)  # replaying the old cookie must not work
    assert c.get("/api/auth/me").status_code == 401


def test_logout_without_cookie_is_204(client):
    assert client().post("/api/auth/logout").status_code == 204


@pytest.mark.parametrize("origin", [None, "http://evil.test"])
def test_logout_requires_matching_origin(client, users, origin):
    c = client()
    _login(c)
    c.headers.pop("Origin", None)
    r = c.post("/api/auth/logout", headers={"Origin": origin} if origin else {})
    assert r.status_code == 403 and r.json()["error"]["type"] == "forbidden"
    assert _sessions(users) == 1


@pytest.mark.parametrize("secure", [False, True])
def test_session_cookie_flags(client, secure):
    r = _login(client(cookie_secure=secure))
    cookies = [h.lower() for h in r.headers.get_list("set-cookie") if h.startswith(SESSION_COOKIE)]
    assert len(cookies) == 1
    sc = cookies[0]
    assert "httponly" in sc and "samesite=lax" in sc and "path=/api" in sc
    assert ("secure" in sc.replace("samesite", "")) is secure
