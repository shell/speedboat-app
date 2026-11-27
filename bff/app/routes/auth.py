"""Sign-in routes: redirect to the IdP, handle its callback, whoami, sign-out."""

import hmac
import logging
import secrets

import jwt
from fastapi import APIRouter, Request, Response
from fastapi.responses import RedirectResponse

from ..auth.sessions import SESSION_COOKIE
from ..auth.workos import IdpError
from ..db.identity import upsert_identity
from ..obs.logging import log_event
from .deps import IdentityDep, check_origin, PoolDep, SessionsDep, SettingsDep, VerifierDep, WorkOSDep

router = APIRouter(prefix="/api/auth")

STATE_COOKIE = "sb_oauth_state"
_STATE_TTL_S = 600
_AUTH_PATH = "/api/auth"


# IdpError.kind -> auth_error shown to the user. A misconfigured client is logged apart from an
# outage (idp_kind) but looks the same to the user.
_IDP_FAILURES = {"invalid_grant": "login_failed", "org_selection_required": "no_organization"}


def _failure(reason: str) -> RedirectResponse:
    r = RedirectResponse(f"/?auth_error={reason}", status_code=302)
    r.delete_cookie(STATE_COOKIE, path=_AUTH_PATH)
    return r


@router.get("/login")
async def login(settings: SettingsDep, workos: WorkOSDep):
    state = secrets.token_urlsafe(32)
    redirect_uri = f"{settings.app_public_url.rstrip('/')}/api/auth/callback"
    r = RedirectResponse(workos.authorize_url(state, redirect_uri), status_code=302)
    r.set_cookie(
        STATE_COOKIE,
        state,
        max_age=_STATE_TTL_S,
        path=_AUTH_PATH,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
    )
    return r


@router.get("/callback")
async def callback(
    request: Request,
    settings: SettingsDep,
    workos: WorkOSDep,
    verifier: VerifierDep,
    sessions: SessionsDep,
    pool: PoolDep,
    code: str | None = None,
    state: str | None = None,
):
    expected = request.cookies.get(STATE_COOKIE)
    if not state or not expected or not hmac.compare_digest(state.encode(), expected.encode()):
        return _failure("state_mismatch")
    if not code:
        return _failure("login_failed")

    try:
        auth = await workos.authenticate_code(code)
        if auth.org_ext_id is None:
            return _failure("no_organization")
        claims = await verifier.averify(auth.access_token)
        if claims.sub != auth.user_ext_id or claims.org_ext_id != auth.org_ext_id:
            return _failure("login_failed")
        org_name = await workos.get_organization_name(auth.org_ext_id)
        async with pool.acquire() as conn:
            identity = await upsert_identity(
                conn,
                org_ext_id=auth.org_ext_id,
                org_name=org_name,
                user_ext_id=auth.user_ext_id,
                email=auth.email,
                role=claims.role,
            )
        # A direct re-login must not leave the previous session row live.
        await sessions.revoke(request.cookies.get(SESSION_COOKIE, ""))
        raw = await sessions.create(identity, claims, auth.refresh_token)
    except IdpError as e:
        reason = _IDP_FAILURES.get(e.kind, "idp_unavailable")
        log_event(
            "auth.callback_failed", logging.WARNING, reason=reason, idp_kind=e.kind, error=type(e).__name__
        )
        return _failure(reason)
    except jwt.InvalidTokenError as e:
        log_event("auth.callback_failed", logging.WARNING, reason="login_failed", error=type(e).__name__)
        return _failure("login_failed")
    except Exception:
        log_event("auth.callback_failed", logging.ERROR, exc_info=True)
        return _failure("login_failed")

    r = RedirectResponse("/", status_code=302)
    r.delete_cookie(STATE_COOKIE, path=_AUTH_PATH)
    _set_session_cookie(r, raw, settings.session_ttl_s, settings.cookie_secure)
    return r


def _set_session_cookie(r: Response, raw: str, ttl_s: int, secure: bool) -> None:
    r.set_cookie(
        SESSION_COOKIE, raw, max_age=ttl_s, path="/api", httponly=True, samesite="lax", secure=secure
    )


@router.get("/me")
async def me(identity: IdentityDep):
    return {
        "user": {"id": str(identity.user_id), "email": identity.email},
        "org": {"id": str(identity.org_id), "name": identity.org_name},
        "role": identity.role,
    }


@router.post("/logout", status_code=204)
async def logout(request: Request, sessions: SessionsDep, settings: SettingsDep):
    # Origin only: no identity resolve, so a stale session or an IdP outage cannot block sign-out.
    check_origin(request)
    await sessions.revoke(request.cookies.get(SESSION_COOKIE, ""))
    r = Response(status_code=204)
    r.delete_cookie(SESSION_COOKIE, path="/api", httponly=True, samesite="lax", secure=settings.cookie_secure)
    return r
