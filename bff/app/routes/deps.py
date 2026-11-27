"""Typed accessors for the services main.py puts on app.state; routes depend on these, never on app.state directly."""

from typing import Annotated

import asyncpg
from fastapi import Depends, Request

from ..auth.identity import Identity, OrgKey
from ..auth.sessions import SESSION_COOKIE, SessionStore
from ..auth.tokens import TokenVerifier
from ..auth.workos import WorkOSClient
from ..chat.service import ChatService
from ..errors import ApiError, ErrorType
from ..faults import Faults, parse_faults
from ..keys.service import OrgKeyService
from ..obs.request_id import request_id_var
from ..parasail import Catalogs
from ..settings import Settings


async def get_settings(request: Request) -> Settings:
    return request.app.state.settings


async def get_catalogs(request: Request) -> Catalogs:
    return request.app.state.catalogs


async def get_chat(request: Request) -> ChatService:
    return request.app.state.chat


SettingsDep = Annotated[Settings, Depends(get_settings)]
CatalogsDep = Annotated[Catalogs, Depends(get_catalogs)]
ChatDep = Annotated[ChatService, Depends(get_chat)]


async def get_faults(request: Request, settings: SettingsDep) -> Faults:
    return parse_faults(request.headers, settings.faults_enabled)


async def get_request_id() -> str | None:
    return request_id_var.get()


FaultsDep = Annotated[Faults, Depends(get_faults)]
RequestIdDep = Annotated[str | None, Depends(get_request_id)]


async def get_sessions(request: Request) -> SessionStore:
    return request.app.state.sessions


async def get_workos(request: Request) -> WorkOSClient:
    return request.app.state.workos


async def get_verifier(request: Request) -> TokenVerifier:
    return request.app.state.verifier


async def get_pool(request: Request) -> asyncpg.Pool:
    return request.app.state.pool


SessionsDep = Annotated[SessionStore, Depends(get_sessions)]
WorkOSDep = Annotated[WorkOSClient, Depends(get_workos)]
VerifierDep = Annotated[TokenVerifier, Depends(get_verifier)]
PoolDep = Annotated[asyncpg.Pool, Depends(get_pool)]

_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def check_origin(request: Request) -> None:
    """CSRF defence on top of SameSite: a mutating request must come from APP_PUBLIC_URL."""
    settings: Settings = request.app.state.settings
    if request.method not in _SAFE_METHODS:
        if request.headers.get("origin") != settings.app_public_url.rstrip("/"):
            raise ApiError(ErrorType.FORBIDDEN, 403, "Cross-origin request rejected.", False)


async def get_identity(request: Request) -> Identity:
    """The signed-in caller, from the `sb_session` cookie. Also stored on request.state.identity
    so the access log can name the org and user.

    Order: Origin check (mutating methods only; CSRF defence on top of SameSite) -> cookie -> resolve.
    """
    check_origin(request)
    raw = request.cookies.get(SESSION_COOKIE)
    if not raw:
        raise ApiError(ErrorType.UNAUTHENTICATED, 401, "Sign in required.", False)
    sessions: SessionStore = request.app.state.sessions
    identity = await sessions.resolve(raw)
    if identity is None:
        raise ApiError(ErrorType.UNAUTHENTICATED, 401, "Sign in required.", False)
    request.state.identity = identity
    return identity


IdentityDep = Annotated[Identity, Depends(get_identity)]


async def get_org_keys(request: Request) -> OrgKeyService:
    return request.app.state.org_keys


OrgKeysDep = Annotated[OrgKeyService, Depends(get_org_keys)]


async def get_org_key(identity: IdentityDep, service: OrgKeysDep) -> OrgKey:
    """The caller's org Parasail key, or 409 when the org has none."""
    key = await service.active_secret(identity)
    if key is not None:
        return key
    raise ApiError(ErrorType.ORG_KEY_MISSING, 409, "Your organization has no active Parasail API key.", False)


async def require_admin(identity: IdentityDep) -> Identity:
    if identity.role != "admin":
        raise ApiError(ErrorType.FORBIDDEN, 403, "Admin access required.", False)
    return identity


OrgKeyDep = Annotated[OrgKey, Depends(get_org_key)]
AdminDep = Annotated[Identity, Depends(require_admin)]
