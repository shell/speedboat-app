from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.auth.identity import Identity
from app.auth.sessions import SESSION_COOKIE
from app.error_handlers import install_error_handlers
from app.routes.deps import IdentityDep
from conftest import ALICE, BASE_SETTINGS

GOOD = "good-cookie"


class FakeStore:
    def __init__(self) -> None:
        self.resolved: list[str] = []

    async def resolve(self, raw: str) -> Identity | None:
        self.resolved.append(raw)
        return ALICE if raw == GOOD else None


def _client(cookie: str | None = None) -> tuple[TestClient, FakeStore]:
    app = FastAPI()
    app.state.settings = BASE_SETTINGS
    store = FakeStore()
    app.state.sessions = store
    install_error_handlers(app)

    @app.get("/me")
    async def me(identity: IdentityDep):
        return {"email": identity.email}

    @app.post("/me")
    async def post_me(identity: IdentityDep):
        return {"email": identity.email}

    client = TestClient(app)
    if cookie is not None:
        client.cookies.set(SESSION_COOKIE, cookie)
    return client, store


def _err(r) -> str:
    return r.json()["error"]["type"]


def test_mutating_request_without_origin_is_forbidden():
    client, store = _client(GOOD)
    r = client.post("/me")
    assert r.status_code == 403 and _err(r) == "forbidden"
    assert store.resolved == []  # Origin is checked before the session is looked up


def test_mutating_request_with_wrong_origin_is_forbidden():
    client, _ = _client(GOOD)
    r = client.post("/me", headers={"Origin": "http://evil.test"})
    assert r.status_code == 403 and _err(r) == "forbidden"


def test_mutating_request_with_app_origin_passes():
    client, _ = _client(GOOD)
    r = client.post("/me", headers={"Origin": BASE_SETTINGS.app_public_url})
    assert r.status_code == 200 and r.json() == {"email": ALICE.email}


def test_get_skips_origin_check():
    client, _ = _client(GOOD)
    r = client.get("/me")
    assert r.status_code == 200


def test_missing_cookie_is_unauthenticated():
    client, store = _client()
    r = client.get("/me")
    assert r.status_code == 401 and _err(r) == "unauthenticated"
    assert store.resolved == []


def test_unknown_session_is_unauthenticated():
    client, _ = _client("nope")
    r = client.get("/me")
    assert r.status_code == 401 and _err(r) == "unauthenticated"
