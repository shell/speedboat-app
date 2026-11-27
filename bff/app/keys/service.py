"""The org's Parasail key: stored encrypted, one active key per org, replaced or revoked by admins."""

import re
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID, uuid4

import asyncpg

from ..auth.identity import Identity, OrgKey
from ..db.pool import org_tx
from ..parasail import Catalogs
from .crypto import Sealed, SecretCipher, key_aad

KEY_PATTERN = re.compile(r"^psk-[A-Za-z0-9_]+-[A-Za-z0-9_]+$")

_META_SQL = (
    "SELECT k.id, k.name, k.prefix, k.last_four, k.created_at, COALESCE(u.email, '') AS created_by_email "
    "FROM org_api_keys k LEFT JOIN users u ON u.id = k.created_by "
)


@dataclass(frozen=True)
class KeyMeta:
    id: UUID
    name: str
    prefix: str
    last_four: str
    created_by_email: str  # "" when the creating user no longer exists
    created_at: datetime


def _meta(row: asyncpg.Record) -> KeyMeta:
    return KeyMeta(
        id=row["id"],
        name=row["name"],
        prefix=row["prefix"],
        last_four=row["last_four"],
        created_by_email=row["created_by_email"],
        created_at=row["created_at"],
    )


def split_secret(secret: str) -> tuple[str, str]:
    """(prefix up to and including the second '-', last four characters)."""
    head, _, rest = secret.partition("-")
    access, _, _ = rest.partition("-")
    return f"{head}-{access}-", secret[-4:]


class OrgKeyService:
    def __init__(self, pool: asyncpg.Pool, cipher: SecretCipher, catalogs: Catalogs):
        self._pool = pool
        self._cipher = cipher
        self._catalogs = catalogs

    async def active(self, identity: Identity) -> KeyMeta | None:
        async with org_tx(self._pool, identity.org_id) as conn:
            row = await conn.fetchrow(
                _META_SQL + "WHERE k.org_id = $1 AND k.revoked_at IS NULL", identity.org_id
            )
        return _meta(row) if row else None

    async def active_secret(self, identity: Identity) -> OrgKey | None:
        async with org_tx(self._pool, identity.org_id) as conn:
            row = await conn.fetchrow(
                "SELECT id, org_id, ciphertext, nonce, kek_version FROM org_api_keys "
                "WHERE org_id = $1 AND revoked_at IS NULL",
                identity.org_id,
            )
        if row is None:
            return None
        secret = self._cipher.decrypt(
            Sealed(row["ciphertext"], row["nonce"], row["kek_version"]),
            aad=key_aad(row["org_id"], row["id"]),
        )
        return OrgKey(row["id"], secret)

    async def replace(self, identity: Identity, *, name: str, secret: str) -> KeyMeta:
        key_id = uuid4()  # generated first: the AAD binds the ciphertext to this id
        sealed = self._cipher.encrypt(secret, aad=key_aad(identity.org_id, key_id))
        prefix, last_four = split_secret(secret)
        async with org_tx(self._pool, identity.org_id) as conn:
            old_id = await conn.fetchval(
                "UPDATE org_api_keys SET revoked_at = now() WHERE org_id = $1 AND revoked_at IS NULL RETURNING id",
                identity.org_id,
            )
            await conn.execute(
                "INSERT INTO org_api_keys (id, org_id, name, prefix, last_four, ciphertext, nonce, kek_version, created_by) "
                "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)",
                key_id,
                identity.org_id,
                name,
                prefix,
                last_four,
                sealed.ciphertext,
                sealed.nonce,
                sealed.kek_version,
                identity.user_id,
            )
            row = await conn.fetchrow(
                _META_SQL + "WHERE k.org_id = $1 AND k.id = $2", identity.org_id, key_id
            )
        if old_id is not None:
            self._catalogs.drop(old_id)
        return _meta(row)

    async def revoke(self, identity: Identity) -> None:
        async with org_tx(self._pool, identity.org_id) as conn:
            old_id = await conn.fetchval(
                "UPDATE org_api_keys SET revoked_at = now() WHERE org_id = $1 AND revoked_at IS NULL RETURNING id",
                identity.org_id,
            )
        if old_id is not None:
            self._catalogs.drop(old_id)
