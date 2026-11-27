"""Typed accessors for the services main.py puts on app.state; routes depend on these, never on app.state directly."""

from typing import Annotated

from fastapi import Depends, Request

from ..auth.identity import Identity, OrgKey
from ..chat.service import ChatService
from ..errors import ApiError, ErrorType
from ..faults import Faults, parse_faults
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


async def get_identity(request: Request) -> Identity:
    """The signed-in caller. Placeholder until sessions exist; the result is also stored on
    request.state.identity so the access log can name the org and user."""
    identity = _resolve_identity(request)
    request.state.identity = identity
    return identity


def _resolve_identity(request: Request) -> Identity:
    raise ApiError(ErrorType.UNAUTHENTICATED, 401, "Sign in required.", False)


IdentityDep = Annotated[Identity, Depends(get_identity)]


async def get_org_key(request: Request, identity: IdentityDep) -> OrgKey:
    """The caller's org Parasail key. Placeholder until the key store lookup exists."""
    raise ApiError(ErrorType.ORG_KEY_MISSING, 409, "Your organization has no active Parasail API key.", False)


async def require_admin(identity: IdentityDep) -> Identity:
    if identity.role != "admin":
        raise ApiError(ErrorType.FORBIDDEN, 403, "Admin access required.", False)
    return identity


OrgKeyDep = Annotated[OrgKey, Depends(get_org_key)]
AdminDep = Annotated[Identity, Depends(require_admin)]
