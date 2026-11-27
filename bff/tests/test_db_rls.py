import asyncpg
import pytest

from app.db.migrate import apply_migrations
from app.db.pool import org_tx

pytestmark = [pytest.mark.db, pytest.mark.anyio]

INSERT_KEY = (
    "INSERT INTO org_api_keys (org_id, name, prefix, last_four, ciphertext, nonce, kek_version) "
    "VALUES ($1, 'k', 'psk-', 'abcd', '\\x00', '\\x00', 1)"
)


@pytest.fixture
async def two_orgs(migrated_db):
    conn = await asyncpg.connect(migrated_db)
    try:
        a = await conn.fetchval("INSERT INTO orgs (external_id, name) VALUES ('a', 'A') RETURNING id")
        b = await conn.fetchval("INSERT INTO orgs (external_id, name) VALUES ('b', 'B') RETURNING id")
        yield conn, a, b
    finally:
        await conn.close()


async def test_migrations_are_idempotent(migrated_db):
    conn = await asyncpg.connect(migrated_db)
    try:
        assert await apply_migrations(conn) == []
    finally:
        await conn.close()


async def test_rls_hides_other_org_keys(two_orgs, app_pool):
    conn, a, b = two_orgs
    await conn.execute(INSERT_KEY, a)
    async with org_tx(app_pool, b) as tx:
        assert await tx.fetchval("SELECT count(*) FROM org_api_keys") == 0
    async with org_tx(app_pool, a) as tx:
        assert await tx.fetchval("SELECT count(*) FROM org_api_keys") == 1


async def test_rls_blocks_cross_org_insert(two_orgs, app_pool):
    _, a, b = two_orgs
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        async with org_tx(app_pool, b) as tx:
            await tx.execute(INSERT_KEY, a)


async def test_no_org_context_sees_nothing(two_orgs, app_pool):
    conn, a, _ = two_orgs
    await conn.execute(INSERT_KEY, a)
    assert await app_pool.fetchval("SELECT count(*) FROM org_api_keys") == 0


async def test_one_active_key_per_org(two_orgs, app_pool):
    conn, a, _ = two_orgs
    await conn.execute(INSERT_KEY, a)
    with pytest.raises(asyncpg.UniqueViolationError):
        await conn.execute(INSERT_KEY, a)


async def test_one_org_per_user(two_orgs, app_pool):
    conn, a, b = two_orgs
    u = await conn.fetchval("INSERT INTO users (external_id, email) VALUES ('u', 'u@x') RETURNING id")
    await conn.execute("INSERT INTO memberships (org_id, user_id, role) VALUES ($1, $2, 'admin')", a, u)
    with pytest.raises(asyncpg.UniqueViolationError):
        await conn.execute("INSERT INTO memberships (org_id, user_id, role) VALUES ($1, $2, 'member')", b, u)


async def test_reused_connection_without_org_context_sees_nothing(two_orgs, app_pool):
    conn, a, _ = two_orgs
    await conn.execute(INSERT_KEY, a)
    async with app_pool.acquire() as c:
        async with c.transaction():
            await c.execute("SELECT set_config('app.org_id', $1, true)", str(a))
        # Same session; app.org_id is now '' rather than NULL.
        assert await c.fetchval("SELECT count(*) FROM org_api_keys") == 0
