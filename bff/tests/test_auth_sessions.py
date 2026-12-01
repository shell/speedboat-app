import hashlib
import base64
import time
from datetime import UTC, datetime

import pytest

from app.auth.identity import Identity
from app.auth.sessions import SessionStore

pytestmark = [pytest.mark.db, pytest.mark.anyio]


class Clock:
    def __init__(self) -> None:
        self.now = time.time()

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def env(app_pool, owner_dsn):
    clock = Clock()
    return SessionStore(app_pool, ttl_s=3600, clock=clock), clock, app_pool


async def _alice(pool, role="admin") -> Identity:
    # app_user has INSERT on the identity tables (they sit outside RLS).
    async with pool.acquire() as conn:
        org = await conn.fetchval("INSERT INTO orgs (name) VALUES ('Acme') RETURNING id")
        user = await conn.fetchval("INSERT INTO users (email) VALUES ('alice@acme.test') RETURNING id")
        await conn.execute("INSERT INTO memberships (org_id, user_id, role) VALUES ($1, $2, $3)", org, user, role)
    return Identity(user_id=user, org_id=org, role=role, email="alice@acme.test", org_name="Acme")


async def _count(pool) -> int:
    async with pool.acquire() as conn:
        return await conn.fetchval("SELECT count(*) FROM sessions")


async def test_create_then_resolve(env):
    store, _, pool = env
    alice = await _alice(pool)
    raw = await store.create(alice)
    assert await store.resolve(raw) == alice


async def test_cookie_value_not_stored_only_its_hash(env):
    store, _, pool = env
    raw = await store.create(await _alice(pool))
    async with pool.acquire() as conn:
        stored = await conn.fetchval("SELECT id_hash FROM sessions")
    decoded = base64.urlsafe_b64decode(raw + "=")
    assert stored == hashlib.sha256(decoded).digest()
    assert raw.encode() not in stored


@pytest.mark.parametrize("garbage", ["", "x", "A" * 42, "A" * 44, "!" * 43, "A" * 42 + "B"])
async def test_garbage_cookie_resolves_none(env, garbage):
    store, _, _ = env
    assert await store.resolve(garbage) is None


async def test_expired_session_resolves_none_and_is_deleted(env):
    store, clock, pool = env
    raw = await store.create(await _alice(pool))
    clock.now += 3601
    assert await store.resolve(raw) is None
    assert await _count(pool) == 0


async def test_role_change_applies_on_the_next_request(env):
    store, _, pool = env
    alice = await _alice(pool)
    raw = await store.create(alice)
    async with pool.acquire() as conn:
        await conn.execute("UPDATE memberships SET role = 'member' WHERE user_id = $1", alice.user_id)
    assert (await store.resolve(raw)).role == "member"


async def test_removed_from_org_ends_the_session(env):
    store, _, pool = env
    alice = await _alice(pool)
    raw = await store.create(alice)
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM memberships WHERE user_id = $1", alice.user_id)
    assert await store.resolve(raw) is None
    assert await _count(pool) == 0


async def test_revoke(env):
    store, _, pool = env
    raw = await store.create(await _alice(pool))
    await store.revoke(raw)
    assert await store.resolve(raw) is None
    await store.revoke("not-a-cookie")  # no error


async def test_expiry_is_ttl_from_creation(env):
    store, clock, pool = env
    await store.create(await _alice(pool))
    async with pool.acquire() as conn:
        expires = await conn.fetchval("SELECT expires_at FROM sessions")
    assert expires == datetime.fromtimestamp(clock.now + 3600, tz=UTC)
