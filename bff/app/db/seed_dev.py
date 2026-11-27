"""Dev-only seed matching dev-idp's fixtures. Runs as the table owner (RLS does not apply)."""

import asyncpg

from ..keys.crypto import SecretCipher, key_aad
from ..keys.service import split_secret
from uuid import uuid4

MOCK_KEY = "psk-mock-mockkey"


async def seed_dev(conn: asyncpg.Connection, cipher: SecretCipher) -> None:
    async with conn.transaction():
        acme = await _org(conn, "org_acme", "Acme")
        await _org(conn, "org_globex", "Globex")
        alice = await conn.fetchval(
            "INSERT INTO users (external_id, email) VALUES ('user_alice', 'alice@acme.test') "
            "ON CONFLICT (external_id) DO UPDATE SET email = EXCLUDED.email RETURNING id"
        )
        await conn.execute(
            "INSERT INTO memberships (org_id, user_id, role) VALUES ($1, $2, 'admin') "
            "ON CONFLICT (user_id) DO NOTHING",
            acme,
            alice,
        )
        await conn.execute("SELECT set_config('app.org_id', $1, true)", str(acme))
        if await conn.fetchval("SELECT 1 FROM org_api_keys WHERE org_id = $1 AND revoked_at IS NULL", acme):
            return
        key_id = uuid4()
        sealed = cipher.encrypt(MOCK_KEY, aad=key_aad(acme, key_id))
        prefix, last_four = split_secret(MOCK_KEY)
        await conn.execute(
            "INSERT INTO org_api_keys (id, org_id, name, prefix, last_four, ciphertext, nonce, kek_version, created_by) "
            "VALUES ($1, $2, 'Mock key', $3, $4, $5, $6, $7, $8)",
            key_id,
            acme,
            prefix,
            last_four,
            sealed.ciphertext,
            sealed.nonce,
            sealed.kek_version,
            alice,
        )


async def _org(conn: asyncpg.Connection, external_id: str, name: str):
    return await conn.fetchval(
        "INSERT INTO orgs (external_id, name) VALUES ($1, $2) "
        "ON CONFLICT (external_id) DO UPDATE SET name = EXCLUDED.name RETURNING id",
        external_id,
        name,
    )
