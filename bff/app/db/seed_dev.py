"""Dev-only seed: two orgs, four users, and Acme's mock Parasail key. Runs as the table owner
(RLS does not apply) and is idempotent. The demo password is public on purpose (the sign-in
page shows it); DEV_SEED=false is what keeps demo users out of a real deployment."""

from uuid import UUID, uuid4

import asyncpg

from ..auth.passwords import hash_password
from ..keys.crypto import SecretCipher, key_aad
from ..keys.service import split_secret

MOCK_KEY = "psk-mock-mockkey"
DEMO_PASSWORD = "demodemo"  # shown on the sign-in page (web/src/components/SignIn.tsx)

# (email, org name or None, role). nora has no org, to show the refusal.
USERS = (
    ("alice@acme.test", "Acme", "admin"),
    ("bob@acme.test", "Acme", "member"),
    ("carol@globex.test", "Globex", "admin"),
    ("nora@none.test", None, None),
)


async def seed_dev(conn: asyncpg.Connection, cipher: SecretCipher) -> None:
    async with conn.transaction():
        orgs = {name: await _org(conn, name) for name in ("Acme", "Globex")}
        users: dict[str, UUID] = {}
        for email, org, role in USERS:
            users[email] = await conn.fetchval(
                "INSERT INTO users (email, password_hash) VALUES ($1, $2) "
                "ON CONFLICT (email) DO UPDATE SET password_hash = EXCLUDED.password_hash RETURNING id",
                email,
                hash_password(DEMO_PASSWORD),
            )
            if org is not None:
                await conn.execute(
                    "INSERT INTO memberships (org_id, user_id, role) VALUES ($1, $2, $3) "
                    "ON CONFLICT (user_id) DO NOTHING",
                    orgs[org],
                    users[email],
                    role,
                )
        await _acme_key(conn, cipher, orgs["Acme"], users["alice@acme.test"])


async def _org(conn: asyncpg.Connection, name: str) -> UUID:
    existing = await conn.fetchval("SELECT id FROM orgs WHERE name = $1", name)
    return existing or await conn.fetchval("INSERT INTO orgs (name) VALUES ($1) RETURNING id", name)


async def _acme_key(conn: asyncpg.Connection, cipher: SecretCipher, acme: UUID, alice: UUID) -> None:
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
