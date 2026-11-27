import asyncio
import os
from pathlib import Path

import asyncpg

from ..keys.crypto import DEV_KEY_ENCRYPTION_KEY, SecretCipher
from .seed_dev import seed_dev

MIGRATIONS_DIR = Path(__file__).parent / "migrations"


async def apply_migrations(conn: asyncpg.Connection) -> list[str]:
    await conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        "name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
    )
    done = {r["name"] for r in await conn.fetch("SELECT name FROM schema_migrations")}
    applied: list[str] = []
    for path in sorted(MIGRATIONS_DIR.glob("[0-9][0-9][0-9]_*.sql")):
        if path.name in done:
            continue
        async with conn.transaction():
            await conn.execute(path.read_text())
            await conn.execute("INSERT INTO schema_migrations (name) VALUES ($1)", path.name)
        applied.append(path.name)
    return applied


async def _run() -> None:
    conn = await asyncpg.connect(os.environ["MIGRATE_DATABASE_URL"])
    try:
        applied = await apply_migrations(conn)
        print(f"applied migrations: {applied}" if applied else "no new migrations")
        if os.environ.get("DEV_SEED") == "true":
            cipher = SecretCipher(os.environ.get("KEY_ENCRYPTION_KEY") or DEV_KEY_ENCRYPTION_KEY)
            await seed_dev(conn, cipher)
            print("seeded dev data")
    finally:
        await conn.close()


def main() -> None:
    asyncio.run(_run())


if __name__ == "__main__":
    main()
