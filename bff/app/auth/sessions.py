"""Server-side sessions in Postgres behind an opaque cookie.

The cookie holds 32 random bytes (urlsafe base64, unpadded); only their SHA-256 is stored.
The IdP refresh token is sealed with AES-GCM bound to that hash. A session is re-checked
with the IdP once its access token's `exp` passes (`revalidate_at`); the refresh runs under
a row lock so concurrent requests on one session refresh exactly once (refresh tokens are
single-use). Never logs cookie values or tokens.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import logging
import re
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

import asyncpg
import jwt

from ..errors import ApiError, ErrorType
from ..keys.crypto import DecryptError, Sealed, SecretCipher, session_aad
from ..obs.logging import log_event
from .identity import Identity
from .tokens import Claims, TokenVerifier
from .workos import AuthResult, IdpError

SESSION_COOKIE = "sb_session"

_RAW_BYTES = 32
_RAW_RE = re.compile(r"[A-Za-z0-9_-]{43}")  # unpadded urlsafe base64 of 32 bytes

_SELECT = """
SELECT s.user_id, s.org_id, s.role, s.revalidate_at, s.expires_at,
       s.refresh_token_enc, s.refresh_token_nonce, s.kek_version,
       u.email, u.external_id AS user_ext_id, o.name AS org_name, o.external_id AS org_ext_id
FROM sessions s
JOIN users u ON u.id = s.user_id
JOIN orgs o ON o.id = s.org_id
JOIN memberships m ON m.user_id = s.user_id AND m.org_id = s.org_id
WHERE s.id_hash = $1
"""


class RefreshingIdp(Protocol):
    async def authenticate_refresh(self, refresh_token: str) -> AuthResult: ...


@dataclass(frozen=True)
class _Unavailable:
    """Outcome of a revalidation that must surface as 503 after the transaction commits."""


def _auth_unavailable() -> ApiError:
    return ApiError(ErrorType.AUTH_UNAVAILABLE, 503, "Sign-in service is unavailable.", True)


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


def _identity(row: asyncpg.Record, role: str | None = None) -> Identity:
    return Identity(
        user_id=row["user_id"],
        org_id=row["org_id"],
        role=role or row["role"],
        email=row["email"],
        org_name=row["org_name"],
    )


class SessionStore:
    def __init__(
        self,
        pool: asyncpg.Pool,
        cipher: SecretCipher,
        idp: RefreshingIdp,
        verifier: TokenVerifier,
        *,
        ttl_s: int,
        clock: Callable[[], float] = time.time,
    ):
        self._pool = pool
        self._cipher = cipher
        self._idp = idp
        self._verifier = verifier
        self._ttl_s = ttl_s
        self._clock = clock

    def _now(self) -> datetime:
        return datetime.fromtimestamp(self._clock(), tz=UTC)

    async def create(self, identity: Identity, claims: Claims, refresh_token: str) -> str:
        raw_bytes = secrets.token_bytes(_RAW_BYTES)
        id_hash = hashlib.sha256(raw_bytes).digest()
        sealed = self._cipher.encrypt(refresh_token, aad=session_aad(id_hash))
        now = self._clock()
        async with self._pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO sessions (id_hash, user_id, org_id, role, idp_session_id, "
                "refresh_token_enc, refresh_token_nonce, kek_version, revalidate_at, expires_at) "
                "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)",
                id_hash,
                identity.user_id,
                identity.org_id,
                identity.role,
                claims.sid,
                sealed.ciphertext,
                sealed.nonce,
                sealed.kek_version,
                datetime.fromtimestamp(claims.exp, tz=UTC),
                datetime.fromtimestamp(now + self._ttl_s, tz=UTC),
            )
        return _encode(raw_bytes)

    async def resolve(self, raw: str) -> Identity | None:
        id_hash = _id_hash(raw)
        if id_hash is None:
            return None
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(_SELECT, id_hash)
            if row is None:
                await _delete_orphan(conn, id_hash)
                return None
            now = self._now()
            if row["expires_at"] <= now:
                await conn.execute("DELETE FROM sessions WHERE id_hash = $1", id_hash)
                return None
            if row["revalidate_at"] > now:
                return _identity(row)
        return await self._revalidate(id_hash)

    async def revoke(self, raw: str) -> None:
        id_hash = _id_hash(raw)
        if id_hash is None:
            return
        async with self._pool.acquire() as conn:
            await conn.execute("DELETE FROM sessions WHERE id_hash = $1", id_hash)

    async def _revalidate(self, id_hash: bytes) -> Identity | None:
        # The row lock is held across the IdP call: a second request on the same session waits
        # here, then sees the fresh revalidate_at and skips the (single-use) refresh.
        async with self._pool.acquire() as conn:
            async with conn.transaction():
                outcome = await self._revalidate_locked(conn, id_hash)
        if isinstance(outcome, _Unavailable):
            raise _auth_unavailable()
        return outcome

    async def _revalidate_locked(self, conn: asyncpg.Connection, id_hash: bytes) -> Identity | None | _Unavailable:
        row = await conn.fetchrow(_SELECT + " FOR UPDATE OF s", id_hash)
        if row is None:
            await _delete_orphan(conn, id_hash)
            return None
        now = self._now()
        if row["expires_at"] <= now:
            await _delete(conn, id_hash)
            return None
        if row["revalidate_at"] > now:
            return _identity(row)  # another request refreshed while we waited for the lock

        aad = session_aad(id_hash)
        try:
            refresh_token = self._cipher.decrypt(
                Sealed(row["refresh_token_enc"], row["refresh_token_nonce"], row["kek_version"]), aad=aad
            )
        except (DecryptError, TypeError):
            log_event("auth.session_ended", logging.WARNING, reason="undecryptable_refresh_token")
            await _delete(conn, id_hash)
            return None

        try:
            result = await self._idp.authenticate_refresh(refresh_token)
        except IdpError as e:
            if e.kind == "invalid_grant":
                log_event("auth.session_ended", reason="invalid_grant")
                await _delete(conn, id_hash)
                return None
            log_event("auth.revalidate_unavailable", logging.WARNING, stage="refresh")
            return _Unavailable()  # nothing written: the row and its refresh token are kept

        # The IdP has rotated the refresh token; from here on the new one must be kept.
        try:
            claims = await self._verifier.averify(result.access_token)
        except IdpError:
            log_event("auth.revalidate_unavailable", logging.WARNING, stage="jwks")
            await self._store_refresh_token(conn, id_hash, result.refresh_token)
            return _Unavailable()
        except jwt.InvalidTokenError as e:
            log_event("auth.session_ended", logging.WARNING, reason="invalid_access_token", error=type(e).__name__)
            await _delete(conn, id_hash)
            return None

        if claims.sub != row["user_ext_id"] or claims.org_ext_id != row["org_ext_id"]:
            log_event("auth.session_ended", reason="identity_changed")
            await _delete(conn, id_hash)
            return None

        sealed = self._cipher.encrypt(result.refresh_token, aad=aad)
        await conn.execute(
            "UPDATE sessions SET refresh_token_enc = $2, refresh_token_nonce = $3, kek_version = $4, "
            "revalidate_at = $5, role = $6, idp_session_id = $7 WHERE id_hash = $1",
            id_hash,
            sealed.ciphertext,
            sealed.nonce,
            sealed.kek_version,
            datetime.fromtimestamp(claims.exp, tz=UTC),
            claims.role,
            claims.sid,
        )
        await conn.execute(
            "UPDATE memberships SET role = $3, updated_at = now() WHERE user_id = $1 AND org_id = $2",
            row["user_id"],
            row["org_id"],
            claims.role,
        )
        return _identity(row, role=claims.role)

    async def _store_refresh_token(self, conn: asyncpg.Connection, id_hash: bytes, refresh_token: str) -> None:
        sealed = self._cipher.encrypt(refresh_token, aad=session_aad(id_hash))
        await conn.execute(
            "UPDATE sessions SET refresh_token_enc = $2, refresh_token_nonce = $3, kek_version = $4 "
            "WHERE id_hash = $1",
            id_hash,
            sealed.ciphertext,
            sealed.nonce,
            sealed.kek_version,
        )


async def _delete(conn: asyncpg.Connection, id_hash: bytes) -> None:
    await conn.execute("DELETE FROM sessions WHERE id_hash = $1", id_hash)


async def _delete_orphan(conn: asyncpg.Connection, id_hash: bytes) -> None:
    """A session whose user is no longer a member of its org is dead: remove it so a later move
    back to that org cannot resurrect it (with its old role)."""
    await conn.execute(
        "DELETE FROM sessions s WHERE s.id_hash = $1 AND NOT EXISTS ("
        "SELECT 1 FROM memberships m WHERE m.user_id = s.user_id AND m.org_id = s.org_id)",
        id_hash,
    )
