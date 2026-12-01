"""Server-side sessions in Postgres behind an opaque cookie.

The cookie holds 32 random bytes (urlsafe base64, unpadded); only their SHA-256 is stored, so a
database dump yields no usable cookie. Each request re-reads the user's membership, so a role
change or removal from the org applies on the next request. Never logs cookie values.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import re
import secrets
import time
from collections.abc import Callable
from datetime import UTC, datetime

import asyncpg

from .identity import Identity

SESSION_COOKIE = "sb_session"

_RAW_BYTES = 32
_RAW_RE = re.compile(r"[A-Za-z0-9_-]{43}")  # unpadded urlsafe base64 of 32 bytes

# The membership join is the authorization check: no membership, no identity.
_SELECT = """
SELECT s.user_id, s.org_id, s.expires_at, m.role, u.email, o.name AS org_name
FROM sessions s
JOIN users u ON u.id = s.user_id
JOIN orgs o ON o.id = s.org_id
JOIN memberships m ON m.user_id = s.user_id AND m.org_id = s.org_id
WHERE s.id_hash = $1
"""


def _id_hash(raw: str) -> bytes | None:
    """sha256 of the decoded cookie, or None for anything that is not a canonical 32-byte token."""
    if not isinstance(raw, str) or not _RAW_RE.fullmatch(raw):
        return None
    try:
        decoded = base64.urlsafe_b64decode(raw + "=")
    except (binascii.Error, ValueError):
        return None
    if len(decoded) != _RAW_BYTES or _encode(decoded) != raw:
        return None
    return hashlib.sha256(decoded).digest()


def _encode(raw_bytes: bytes) -> str:
    return base64.urlsafe_b64encode(raw_bytes).rstrip(b"=").decode()


class SessionStore:
    def __init__(self, pool: asyncpg.Pool, *, ttl_s: int, clock: Callable[[], float] = time.time):
        self._pool = pool
        self._ttl_s = ttl_s
        self._clock = clock

    def _now(self) -> datetime:
        return datetime.fromtimestamp(self._clock(), tz=UTC)

    async def create(self, identity: Identity) -> str:
        """Insert a session for `identity`; returns the raw cookie value (shown once, never stored)."""
        raw_bytes = secrets.token_bytes(_RAW_BYTES)
        async with self._pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO sessions (id_hash, user_id, org_id, expires_at) VALUES ($1, $2, $3, $4)",
                hashlib.sha256(raw_bytes).digest(),
                identity.user_id,
                identity.org_id,
                datetime.fromtimestamp(self._clock() + self._ttl_s, tz=UTC),
            )
        return _encode(raw_bytes)

    async def resolve(self, raw: str) -> Identity | None:
        id_hash = _id_hash(raw)
        if id_hash is None:
            return None
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(_SELECT, id_hash)
            if row is None or row["expires_at"] <= self._now():
                # Expired, or the user left the org: the session is dead, remove it.
                await conn.execute("DELETE FROM sessions WHERE id_hash = $1", id_hash)
                return None
        return Identity(
            user_id=row["user_id"],
            org_id=row["org_id"],
            role=row["role"],
            email=row["email"],
            org_name=row["org_name"],
        )

    async def revoke(self, raw: str) -> None:
        id_hash = _id_hash(raw)
        if id_hash is None:
            return
        async with self._pool.acquire() as conn:
            await conn.execute("DELETE FROM sessions WHERE id_hash = $1", id_hash)
