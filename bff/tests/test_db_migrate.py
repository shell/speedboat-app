import uuid
from urllib.parse import urlsplit, urlunsplit

import asyncpg
import pytest

from app.db.migrate import apply_migrations, ensure_app_role
from app.db.seed_dev import seed_dev
from app.keys.crypto import DEV_KEY_ENCRYPTION_KEY, SecretCipher
from db_fixtures import _reset_schema

pytestmark = [pytest.mark.db, pytest.mark.anyio]


def _dsn(owner_dsn: str, *, user: str | None = None, password: str | None = None, db: str | None = None) -> str:
    parts = urlsplit(owner_dsn)
    host = parts.hostname or "localhost"
    netloc = f"{user or parts.username}:{password or parts.password}@{host}:{parts.port}"
    return urlunsplit((parts.scheme, netloc, f"/{db}" if db else parts.path, "", ""))


async def _role_flags(conn, role):
    return await conn.fetchrow(
        "SELECT rolcanlogin, rolbypassrls, rolsuper FROM pg_roles WHERE rolname = $1", role
    )


async def _can_login(owner_dsn, role, password) -> bool:
    try:
        c = await asyncpg.connect(_dsn(owner_dsn, user=role, password=password))
    except asyncpg.InvalidPasswordError:
        return False
    await c.close()
    return True


async def test_ensure_app_role_creates_login_nobypass_role(migrated_db):
    role = f"t_app_{uuid.uuid4().hex[:8]}"
    conn = await asyncpg.connect(migrated_db)
    try:
        await ensure_app_role(conn, "pw-one", role)
        flags = await _role_flags(conn, role)
        assert flags["rolcanlogin"] is True
        assert flags["rolbypassrls"] is False
        assert flags["rolsuper"] is False
        assert await _can_login(migrated_db, role, "pw-one")
    finally:
        await conn.execute(f'DROP OWNED BY "{role}"; DROP ROLE IF EXISTS "{role}"')
        await conn.close()


async def test_ensure_app_role_is_idempotent_and_resets_password_and_bypass(migrated_db):
    role = f"t_app_{uuid.uuid4().hex[:8]}"
    conn = await asyncpg.connect(migrated_db)
    try:
        await ensure_app_role(conn, "pw-one", role)
        await conn.execute(f'ALTER ROLE "{role}" BYPASSRLS')
        await ensure_app_role(conn, "pw-two", role)
        assert (await _role_flags(conn, role))["rolbypassrls"] is False
        assert await _can_login(migrated_db, role, "pw-two")
        assert not await _can_login(migrated_db, role, "pw-one")
    finally:
        await conn.execute(f'DROP OWNED BY "{role}"; DROP ROLE IF EXISTS "{role}"')
        await conn.close()


async def test_ensure_app_role_creates_role_then_migrations_grant(migrated_db):
    name = f"speedboat_t_{uuid.uuid4().hex[:8]}"
    admin = await asyncpg.connect(migrated_db)
    try:
        await admin.execute(f'CREATE DATABASE "{name}"')
        scratch = await asyncpg.connect(_dsn(migrated_db, db=name))
        try:
            # app_user already exists cluster-wide; keep its password unchanged
            await ensure_app_role(scratch, "app_user")
            await apply_migrations(scratch)
            assert await scratch.fetchval(
                "SELECT has_table_privilege('app_user', 'org_api_keys', 'SELECT')"
            )
        finally:
            await scratch.close()
    finally:
        await admin.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = $1", name
        )
        await admin.execute(f'DROP DATABASE IF EXISTS "{name}"')
        await admin.close()


async def test_seed_dev_is_idempotent(migrated_db):
    conn = await asyncpg.connect(migrated_db)
    try:
        await _reset_schema(conn)
        await apply_migrations(conn)
        cipher = SecretCipher(DEV_KEY_ENCRYPTION_KEY)
        await seed_dev(conn, cipher)
        await seed_dev(conn, cipher)
        assert await conn.fetchval("SELECT count(*) FROM org_api_keys WHERE revoked_at IS NULL") == 1
        assert await conn.fetchval(
            "SELECT count(*) FROM memberships m JOIN users u ON u.id = m.user_id "
            "WHERE u.email = 'alice@acme.test'"
        ) == 1
        assert await conn.fetchval("SELECT count(*) FROM users WHERE password_hash LIKE 'scrypt$%'") == 4
    finally:
        await conn.execute("TRUNCATE orgs, users, memberships, sessions, org_api_keys CASCADE")
        await conn.close()
