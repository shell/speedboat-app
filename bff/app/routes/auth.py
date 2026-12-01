"""Sign-in routes: email + password login, whoami, sign-out."""

import asyncio

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ..auth.identity import Identity
from ..auth.passwords import DUMMY_HASH, verify_password
from ..auth.sessions import SESSION_COOKIE
from ..db.identity import find_login
from ..errors import ApiError, ErrorType
from ..obs.logging import log_event
from .deps import IdentityDep, PoolDep, SessionsDep, SettingsDep, check_origin

router = APIRouter(prefix="/api/auth")


class LoginBody(BaseModel):
    email: str = Field(min_length=1, max_length=254)
    password: str = Field(min_length=1, max_length=1024)


def _me(identity: Identity) -> dict:
    return {
        "user": {"id": str(identity.user_id), "email": identity.email},
        "org": {"id": str(identity.org_id), "name": identity.org_name},
        "role": identity.role,
    }


@router.post("/login")
async def login(body: LoginBody, request: Request, settings: SettingsDep, sessions: SessionsDep, pool: PoolDep):
    # Origin check stops another site from signing the browser into an account it controls.
    check_origin(request)
    async with pool.acquire() as conn:
        record = await find_login(conn, body.email)
    stored = record.password_hash if record and record.password_hash else DUMMY_HASH
    # scrypt is CPU-bound; keep it off the event loop. An unknown email still pays for one hash.
    ok = await asyncio.to_thread(verify_password, body.password, stored)
    if not (ok and record and record.password_hash):
        log_event("auth.login_failed", reason="bad_credentials")
        raise ApiError(ErrorType.UNAUTHENTICATED, 401, "Invalid email or password.", False)
    if record.identity is None:
        log_event("auth.login_failed", reason="no_organization")
        raise ApiError(ErrorType.FORBIDDEN, 403, "Your account isn't in an organization yet.", False)

    # Signing in again must not leave the previous session row live.
    await sessions.revoke(request.cookies.get(SESSION_COOKIE, ""))
    raw = await sessions.create(record.identity)
    request.state.identity = record.identity  # the access log names the org and user
    log_event("auth.login", org_id=str(record.identity.org_id), user_id=str(record.identity.user_id))

    r = JSONResponse(_me(record.identity))
    r.set_cookie(
        SESSION_COOKIE,
        raw,
        max_age=settings.session_ttl_s,
        path="/api",
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
    )
    return r


@router.get("/me")
async def me(identity: IdentityDep):
    return _me(identity)


@router.post("/logout", status_code=204)
async def logout(request: Request, sessions: SessionsDep, settings: SettingsDep):
    # Origin only: no identity resolve, so a stale session cannot block sign-out.
    check_origin(request)
    await sessions.revoke(request.cookies.get(SESSION_COOKIE, ""))
    r = Response(status_code=204)
    r.delete_cookie(SESSION_COOKIE, path="/api", httponly=True, samesite="lax", secure=settings.cookie_secure)
    return r
