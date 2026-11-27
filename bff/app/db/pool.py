from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

import asyncpg


async def create_pool(dsn: str) -> asyncpg.Pool:
    # min_size=0: the BFF must start even when the DB is unreachable.
    return await asyncpg.create_pool(dsn, min_size=0, max_size=10)


@asynccontextmanager
async def org_tx(pool: asyncpg.Pool, org_id: UUID) -> AsyncIterator[asyncpg.Connection]:
    """Transaction scoped to one org; RLS policies read app.org_id."""
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute("SELECT set_config('app.org_id', $1, true)", str(org_id))
            yield conn
