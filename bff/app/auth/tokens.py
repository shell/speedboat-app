"""Verification of IdP access tokens against the IdP's JWKS (RS256 only)."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import jwt
from jwt.exceptions import PyJWKClientConnectionError, PyJWKClientError

from .workos import IdpError

JwksFetch = Callable[[str], dict[str, Any]]


@dataclass(frozen=True)
class Claims:
    sub: str
    sid: str
    org_ext_id: str | None
    role: str  # "admin" or "member"; anything else (or absent) is "member"
    exp: int


class _JwksClient(jwt.PyJWKClient):
    """PyJWKClient whose HTTP fetch can be replaced (tests use an httpx MockTransport).

    Used from worker threads (TokenVerifier.averify). PyJWT already holds an internal RLock in
    get_signing_key; ours makes the lookup + cache + cooldown bookkeeping thread-safe without
    relying on that detail.
    """

    def __init__(self, uri: str, fetch: JwksFetch | None):
        super().__init__(uri, cache_jwk_set=True, lifespan=300, timeout=5)
        self._fetch = fetch
        self._lock = threading.RLock()

    def get_signing_key(self, kid: str) -> jwt.PyJWK:
        with self._lock:
            return super().get_signing_key(kid)

    def fetch_data(self) -> Any:
        if self._fetch is None:
            return super().fetch_data()
        try:
            return self._fetch(self.uri)
        except Exception as e:
            raise PyJWKClientConnectionError(f"JWKS fetch failed: {type(e).__name__}") from None


class TokenVerifier:
    def __init__(self, jwks_url: str, issuer: str, *, fetch: JwksFetch | None = None):
        self._jwks = _JwksClient(jwks_url, fetch)
        self._issuer = issuer

    async def averify(self, token: str) -> Claims:
        """`verify` on a worker thread, so a slow JWKS fetch never blocks the event loop."""
        return await asyncio.to_thread(self.verify, token)

    def verify(self, token: str) -> Claims:
        """Raises jwt.InvalidTokenError for any invalid token, IdpError("unavailable") if the JWKS is unreachable.

        Synchronous and may block on a JWKS fetch (cold cache, cache expiry every 5 min, unknown
        kid). Async code must use `averify`.
        """
        try:
            key = self._jwks.get_signing_key_from_jwt(token)
        except PyJWKClientConnectionError:
            raise IdpError("unavailable", "JWKS unreachable") from None
        except PyJWKClientError as e:
            raise jwt.InvalidTokenError(f"no usable signing key: {e}") from None
        payload = jwt.decode(
            token,
            key.key,
            algorithms=["RS256"],
            issuer=self._issuer,
            options={"require": ["exp", "iss", "sub", "sid"]},
        )
        org = payload.get("org_id")
        return Claims(
            sub=str(payload["sub"]),
            sid=str(payload["sid"]),
            org_ext_id=str(org) if org else None,
            role="admin" if payload.get("role") == "admin" else "member",
            exp=int(payload["exp"]),
        )
