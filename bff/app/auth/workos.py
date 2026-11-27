"""Thin async client for the WorkOS User Management API (or dev-idp, which speaks the same contract).

Never logs or embeds tokens, codes or the API key in exceptions.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal
from urllib.parse import quote, urlencode

import httpx

from ..settings import Settings

# invalid_grant: the code/refresh token is dead. org_selection_required: the user belongs to several
# orgs and WorkOS wants one chosen (we do not support that). misconfigured: any other 4xx, i.e. our
# client id/secret/URL is wrong. unavailable: outage, 5xx, bad payload.
IdpErrorKind = Literal["invalid_grant", "org_selection_required", "misconfigured", "unavailable"]

_TIMEOUT = httpx.Timeout(10.0, connect=5.0)


class IdpError(Exception):
    def __init__(self, kind: IdpErrorKind, detail: str = ""):
        super().__init__(f"{kind}: {detail}" if detail else kind)
        self.kind: IdpErrorKind = kind


@dataclass(frozen=True)
class AuthResult:
    user_ext_id: str
    email: str
    org_ext_id: str | None
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)


class WorkOSClient:
    def __init__(self, http: httpx.AsyncClient, *, client_id: str, api_key: str, authorize_base_url: str):
        self._http = http
        self._client_id = client_id
        self._api_key = api_key
        self._authorize_base_url = authorize_base_url.rstrip("/")

    def __repr__(self) -> str:
        return f"WorkOSClient(client_id={self._client_id!r})"

    @classmethod
    def create(cls, settings: Settings, *, transport: httpx.AsyncBaseTransport | None = None) -> WorkOSClient:
        http = httpx.AsyncClient(
            base_url=settings.workos_api_base_url.rstrip("/"), transport=transport, timeout=_TIMEOUT
        )
        return cls(
            http,
            client_id=settings.workos_client_id,
            api_key=settings.workos_api_key,
            authorize_base_url=settings.workos_authorize_base_url,
        )

    def authorize_url(self, state: str, redirect_uri: str) -> str:
        query = urlencode(
            {
                "client_id": self._client_id,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "state": state,
                "provider": "authkit",
            }
        )
        return f"{self._authorize_base_url}/user_management/authorize?{query}"

    async def authenticate_code(self, code: str) -> AuthResult:
        return await self._authenticate({"grant_type": "authorization_code", "code": code})

    async def authenticate_refresh(self, refresh_token: str) -> AuthResult:
        return await self._authenticate({"grant_type": "refresh_token", "refresh_token": refresh_token})

    async def get_organization_name(self, org_ext_id: str) -> str:
        body = await self._request(
            "GET",
            f"/organizations/{quote(org_ext_id, safe='')}",
            headers={"Authorization": f"Bearer {self._api_key}"},
        )
        try:
            return str(body["name"])
        except (KeyError, TypeError):
            raise IdpError("unavailable", "malformed organization response") from None

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _authenticate(self, grant: dict[str, str]) -> AuthResult:
        payload = {"client_id": self._client_id, "client_secret": self._api_key, **grant}
        body = await self._request("POST", "/user_management/authenticate", json=payload)
        try:
            user = body["user"]
            return AuthResult(
                user_ext_id=str(user["id"]),
                email=str(user["email"]),
                org_ext_id=body.get("organization_id") or None,
                access_token=str(body["access_token"]),
                refresh_token=str(body["refresh_token"]),
            )
        except (KeyError, TypeError):
            raise IdpError("unavailable", "malformed authenticate response") from None

    async def _request(self, method: str, path: str, **kwargs) -> dict:
        try:
            r = await self._http.request(method, path, **kwargs)
        except httpx.HTTPError as e:
            # The exception type is enough; its message could carry the request URL only, never the body.
            raise IdpError("unavailable", type(e).__name__) from None
        if r.status_code == 400:
            code = _error_code(r)
            if code == "invalid_grant":
                raise IdpError("invalid_grant")
            if code == "organization_selection_required":
                raise IdpError("org_selection_required")
        if 400 <= r.status_code < 500:
            # 401 invalid_client and friends: our configuration is wrong, not the IdP down.
            raise IdpError("misconfigured", f"HTTP {r.status_code}")
        if r.status_code != 200:
            raise IdpError("unavailable", f"HTTP {r.status_code}")
        try:
            body = r.json()
        except ValueError:
            raise IdpError("unavailable", "non-JSON response") from None
        if not isinstance(body, dict):
            raise IdpError("unavailable", "non-object response")
        return body


def _error_code(r: httpx.Response) -> str | None:
    try:
        body = r.json()
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    # WorkOS puts its error code in `code`; the OAuth-style `error` is accepted too (dev-idp uses it).
    return body.get("code") or body.get("error")
