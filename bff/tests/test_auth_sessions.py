import asyncio
import base64
import time

import pytest

from app.auth.sessions import SessionStore
from app.auth.tokens import TokenVerifier
from app.auth.workos import AuthResult, IdpError
from app.db.identity import upsert_identity
from app.errors import ApiError, ErrorType
from app.keys.crypto import DEV_KEY_ENCRYPTION_KEY, SecretCipher
from tests.auth_fixtures import ISSUER, JWKS_URL, jwks_fetch, make_token

pytestmark = [pytest.mark.db, pytest.mark.anyio]

REFRESH_1 = "rt-first-0123456789abcdef"
REFRESH_2 = "rt-second-fedcba9876543210"


class Clock:
    def __init__(self) -> None:
        self.now = time.time()

    def __call__(self) -> float:
        return self.now


class FakeIdp:
    """Stands in for WorkOSClient.authenticate_refresh; counts calls and can delay or fail."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.delay = 0.0
        self.error: Exception | None = None
        self.org_ext_id: str | None = "org_acme"
        self.role = "admin"
        self.next_refresh = REFRESH_2

    async def authenticate_refresh(self, refresh_token: str) -> AuthResult:
        self.calls.append(refresh_token)
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error is not None:
            raise self.error
        token = make_token(org_id=self.org_ext_id, role=self.role, exp=int(time.time()) + 3600)
        return AuthResult(
            user_ext_id="user_alice",
            email="alice@acme.test",
            org_ext_id=self.org_ext_id,
            access_token=token,
            refresh_token=self.next_refresh,
        )


@pytest.fixture
def verifier() -> TokenVerifier:
    return TokenVerifier(JWKS_URL, ISSUER, fetch=jwks_fetch())


@pytest.fixture
def env(app_pool, verifier):
    clock = Clock()
    idp = FakeIdp()
    store = SessionStore(
        app_pool, SecretCipher(DEV_KEY_ENCRYPTION_KEY), idp, verifier, ttl_s=3600, clock=clock
    )
    return store, idp, clock, app_pool


async def _alice(pool, *, org="org_acme", org_name="Acme", role="admin"):
    async with pool.acquire() as conn:
        return await upsert_identity(
            conn, org_ext_id=org, org_name=org_name, user_ext_id="user_alice",
            email="alice@acme.test", role=role,
        )


async def _login(env, verifier, *, exp_in=300):
    store, _, clock, pool = env
    identity = await _alice(pool)
    claims = verifier.verify(make_token(exp=int(clock.now) + exp_in))
    raw = await store.create(identity, claims, REFRESH_1)
    return identity, raw


async def _session_count(pool) -> int:
    async with pool.acquire() as conn:
        return await conn.fetchval("SELECT count(*) FROM sessions")


async def test_create_then_resolve(env, verifier):
    store, idp, _, _ = env
    identity, raw = await _login(env, verifier)
    assert len(base64.urlsafe_b64decode(raw + "=")) == 32
    assert await store.resolve(raw) == identity
    assert identity.org_name == "Acme" and identity.email == "alice@acme.test"
    assert idp.calls == []


async def test_cookie_value_not_stored(env, verifier):
    _, _, _, pool = env
    _, raw = await _login(env, verifier)
    raw_bytes = base64.urlsafe_b64decode(raw + "=")
    async with pool.acquire() as conn:
        rows = await conn.fetch("SELECT * FROM sessions")
    assert len(rows) == 1
    for value in rows[0].values():
        blob = value if isinstance(value, bytes) else str(value).encode()
        assert raw.encode() not in blob and raw_bytes not in blob
    assert REFRESH_1.encode() not in rows[0]["refresh_token_enc"]
    assert rows[0]["kek_version"] == 1 and rows[0]["idp_session_id"] == "idp_sess_1"


@pytest.mark.parametrize(
    "garbage",
    [
        "",
        "abc",
        "!" * 43,
        "a" * 200,
        base64.urlsafe_b64encode(b"x" * 31).decode(),
        base64.urlsafe_b64encode(b"x" * 32).decode().rstrip("="),  # well-formed, unknown
        "\x00\xff",
    ],
)
async def test_garbage_cookie_resolves_none(env, garbage):
    store, _, _, _ = env
    assert await store.resolve(garbage) is None


async def test_expired_session_resolves_none(env, verifier):
    store, idp, clock, _ = env
    _, raw = await _login(env, verifier, exp_in=86400)
    clock.now += 3601
    assert await store.resolve(raw) is None
    assert idp.calls == []


async def test_revalidates_after_exp(env, verifier):
    store, idp, clock, _ = env
    _, raw = await _login(env, verifier)
    clock.now += 301
    idp.role = "member"
    identity = await store.resolve(raw)
    assert identity is not None and identity.role == "member"
    assert idp.calls == [REFRESH_1]
    # Fresh again: no further refresh until the new token's exp.
    assert (await store.resolve(raw)).role == "member"
    assert len(idp.calls) == 1
    # Past the session TTL (3600 s) the session is over: no refresh is attempted.
    clock.now += 3700
    assert await store.resolve(raw) is None
    assert idp.calls == [REFRESH_1]


async def test_rotated_refresh_token_is_used_next(app_pool, verifier):
    clock = Clock()
    idp = FakeIdp()
    store = SessionStore(
        app_pool, SecretCipher(DEV_KEY_ENCRYPTION_KEY), idp, verifier, ttl_s=86400, clock=clock
    )
    _, raw = await _login((store, idp, clock, app_pool), verifier)
    clock.now += 301
    assert await store.resolve(raw) is not None
    clock.now += 3601
    idp.next_refresh = "rt-third"
    assert await store.resolve(raw) is not None
    assert idp.calls == [REFRESH_1, REFRESH_2]


async def test_concurrent_revalidation_refreshes_once(env, verifier):
    store, idp, clock, _ = env
    identity, raw = await _login(env, verifier)
    clock.now += 301
    idp.delay = 0.3
    a, b = await asyncio.gather(store.resolve(raw), store.resolve(raw))
    assert a == identity and b == identity
    assert idp.calls == [REFRESH_1]


async def test_org_change_on_refresh_ends_session(env, verifier):
    store, idp, clock, pool = env
    _, raw = await _login(env, verifier)
    clock.now += 301
    idp.org_ext_id = "org_globex"
    assert await store.resolve(raw) is None
    assert await _session_count(pool) == 0


async def test_invalid_grant_ends_session(env, verifier):
    store, idp, clock, pool = env
    _, raw = await _login(env, verifier)
    clock.now += 301
    idp.error = IdpError("invalid_grant")
    assert await store.resolve(raw) is None
    assert await _session_count(pool) == 0


async def test_idp_down_raises_auth_unavailable_and_keeps_session(env, verifier):
    store, idp, clock, pool = env
    identity, raw = await _login(env, verifier)
    clock.now += 301
    idp.error = IdpError("unavailable")
    with pytest.raises(ApiError) as ei:
        await store.resolve(raw)
    assert ei.value.type == ErrorType.AUTH_UNAVAILABLE and ei.value.status == 503
    assert ei.value.retryable is True
    assert await _session_count(pool) == 1
    idp.error = None
    assert await store.resolve(raw) == identity


async def test_revoke(env, verifier):
    store, _, _, pool = env
    _, raw = await _login(env, verifier)
    await store.revoke(raw)
    assert await store.resolve(raw) is None
    assert await _session_count(pool) == 0
    await store.revoke("garbage")  # no error


async def test_upsert_identity_moves_membership(env, verifier):
    store, _, _, pool = env
    first, raw = await _login(env, verifier)
    moved = await _alice(pool, org="org_globex", org_name="Globex", role="member")
    assert moved.user_id == first.user_id
    assert moved.org_id != first.org_id and moved.org_name == "Globex" and moved.role == "member"
    async with pool.acquire() as conn:
        rows = await conn.fetch("SELECT org_id, role FROM memberships")
    assert [(r["org_id"], r["role"]) for r in rows] == [(moved.org_id, "member")]
    # Sessions minted for the old org are deleted by the move, not just orphaned...
    assert await _session_count(pool) == 0
    assert await store.resolve(raw) is None
    # ...so moving back cannot resurrect the old cookie (with its old role).
    await _alice(pool, org="org_acme", org_name="Acme", role="member")
    assert await store.resolve(raw) is None
    # Renames update the org.
    again = await _alice(pool, org="org_globex", org_name="Globex Corp", role="admin")
    assert again.org_id == moved.org_id and again.org_name == "Globex Corp" and again.role == "admin"


async def test_upsert_keeps_sessions_in_same_org(env, verifier):
    store, _, _, pool = env
    _, raw = await _login(env, verifier)
    await _alice(pool, role="member")  # same org, new role (e.g. a second login)
    assert await _session_count(pool) == 1
    assert await store.resolve(raw) is not None


async def test_session_without_membership_is_deleted(env, verifier):
    store, _, _, pool = env
    _, raw = await _login(env, verifier)
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM memberships")
    assert await store.resolve(raw) is None
    assert await _session_count(pool) == 0


async def test_stale_session_without_membership_is_deleted_without_refresh(env, verifier):
    store, idp, clock, pool = env
    _, raw = await _login(env, verifier)
    clock.now += 301
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM memberships")
    assert await store.resolve(raw) is None
    assert await _session_count(pool) == 0
    assert idp.calls == []
