import asyncio
import os

import asyncpg
import pytest

from app.db.migrate import apply_migrations
from app.db.pool import create_pool

OWNER_DSN = os.environ.get(
    "TEST_DATABASE_URL", "postgresql://speedboat:speedboat@localhost:5433/speedboat_test"
)
APP_DSN = os.environ.get(
    "TEST_APP_DATABASE_URL", "postgresql://app_user:app_user@localhost:5433/speedboat_test"
)

TABLES = "orgs, users, memberships, sessions, org_api_keys"


@pytest.fixture(scope="session")
def owner_dsn() -> str:
    return OWNER_DSN


@pytest.fixture(scope="session")
def app_dsn() -> str:
    return APP_DSN


async def _reset_schema(conn: asyncpg.Connection) -> None:
    await conn.execute(
        "DROP SCHEMA public CASCADE; CREATE SCHEMA public; "
        "GRANT USAGE ON SCHEMA public TO app_user"
    )
    await apply_migrations(conn)


async def _probe() -> None:
    conn = await asyncpg.connect(OWNER_DSN, timeout=3)
    await conn.close()


async def _setup() -> None:
    conn = await asyncpg.connect(OWNER_DSN, timeout=3)
    try:
        await _reset_schema(conn)
    finally:
        await conn.close()


@pytest.fixture(scope="session")
def migrated_db(owner_dsn: str) -> str:
    # Skip only when the server is unreachable; a broken migration must fail.
    try:
        asyncio.run(_probe())
    except (OSError, TimeoutError, asyncpg.CannotConnectNowError):
        pytest.skip("Postgres not reachable at TEST_DATABASE_URL")
    asyncio.run(_setup())
    return owner_dsn


@pytest.fixture
async def app_pool(migrated_db: str, app_dsn: str):
    pool = await create_pool(app_dsn)
    try:
        yield pool
    finally:
        await pool.close()
        conn = await asyncpg.connect(migrated_db)
        try:
            await conn.execute(f"TRUNCATE {TABLES} CASCADE")
        finally:
            await conn.close()
