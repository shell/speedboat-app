"""Verification of IdP access tokens against the IdP's JWKS (RS256 only)."""

from __future__ import annotations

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
    """PyJWKClient whose HTTP fetch can be replaced (tests use an httpx MockTransport)."""

    def __init__(self, uri: str, fetch: JwksFetch | None):
        super().__init__(uri, cache_jwk_set=True, lifespan=300, timeout=5)
        self._fetch = fetch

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

    def verify(self, token: str) -> Claims:
        """Raises jwt.InvalidTokenError for any invalid token, IdpError("unavailable") if the JWKS is unreachable.

        Synchronous: the JWKS is cached, so only a cold cache or an unknown kid does (blocking) I/O.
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
