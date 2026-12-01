import asyncio
import os
from collections.abc import Mapping
from pathlib import Path

import asyncpg

from ..settings import _flag
from ..keys.crypto import DEV_KEY_ENCRYPTION_KEY, SecretCipher
from .seed_dev import DEFAULT_DEV_PASSWORD, seed_dev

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


async def ensure_app_role(conn: asyncpg.Connection, password: str, role: str = "app_user") -> None:
    """Create/refresh the non-RLS-bypassing app role (Railway Postgres does not run init.sql).

    DDL cannot take bind params, so the server quotes identifiers and literals.
    The formatted statements contain the password and must never be logged.
    """
    if not await conn.fetchval("SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = $1)", role):
        await conn.execute(await conn.fetchval("SELECT format('CREATE ROLE %I', $1::text)", role))
    await conn.execute(
        await conn.fetchval(
            "SELECT format('ALTER ROLE %I WITH LOGIN NOBYPASSRLS NOSUPERUSER PASSWORD %L', "
            "$1::text, $2::text)",
            role,
            password,
        )
    )
    await conn.execute(
        await conn.fetchval("SELECT format('GRANT USAGE ON SCHEMA public TO %I', $1::text)", role)
    )


def check_kek(env: Mapping[str, str]) -> None:
    """Refuse to migrate/seed with the dev master key on a secure (deployed) setup."""
    kek = env.get("KEY_ENCRYPTION_KEY") or DEV_KEY_ENCRYPTION_KEY
    if _flag(env.get("COOKIE_SECURE", "")) and kek == DEV_KEY_ENCRYPTION_KEY:
        raise SystemExit(
            "refusing to run the migrate step with the dev KEY_ENCRYPTION_KEY with COOKIE_SECURE "
            "set: set a real KEY_ENCRYPTION_KEY first"
        )


def seed_password(env: Mapping[str, str]) -> str:
    """The demo users' password. A secure (deployed) setup must not use the public default."""
    password = env.get("DEV_SEED_PASSWORD") or DEFAULT_DEV_PASSWORD
    if _flag(env.get("COOKIE_SECURE", "")) and password == DEFAULT_DEV_PASSWORD:
        raise SystemExit("refusing to seed the default DEV_SEED_PASSWORD with COOKIE_SECURE set")
    return password


async def _run() -> None:
    check_kek(os.environ)
    conn = await asyncpg.connect(os.environ["MIGRATE_DATABASE_URL"])
    try:
        if pw := os.environ.get("APP_DB_PASSWORD"):
            await ensure_app_role(conn, pw)
            print("ensured app role")
        applied = await apply_migrations(conn)
        print(f"applied migrations: {applied}" if applied else "no new migrations")
        if os.environ.get("DEV_SEED") == "true":
            cipher = SecretCipher(os.environ.get("KEY_ENCRYPTION_KEY") or DEV_KEY_ENCRYPTION_KEY)
            await seed_dev(conn, cipher, seed_password(os.environ))
            print("seeded dev data")
    finally:
        await conn.close()


def main() -> None:
    asyncio.run(_run())


if __name__ == "__main__":
    main()
