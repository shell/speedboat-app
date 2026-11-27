"""Dev-only, WorkOS User Management-shaped identity provider (in-memory state)."""
import hmac
import json
import os
import secrets
import time
from html import escape
from pathlib import Path
from urllib.parse import urlencode

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, Header, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from jwt.algorithms import RSAAlgorithm

CODE_TTL = 60


def secrets_match(a: object, b: str) -> bool:
    # compare bytes: hmac.compare_digest raises TypeError on non-ASCII str;
    # surrogatepass keeps this total for lone surrogates from json.loads
    return hmac.compare_digest(str(a).encode(errors="surrogatepass"), b.encode(errors="surrogatepass"))


def create_app() -> FastAPI:
    client_id = os.getenv("DEV_IDP_CLIENT_ID", "client_dev")
    client_secret = os.getenv("DEV_IDP_CLIENT_SECRET", "sk_dev_secret")
    issuer = os.getenv("DEV_IDP_ISSUER", f"http://dev-idp:8081/user_management/{client_id}")
    access_ttl = int(os.getenv("DEV_IDP_ACCESS_TTL", "300"))
    redirect_uris = {
        u.strip()
        for u in os.getenv(
            "DEV_IDP_REDIRECT_URIS",
            "http://localhost:8080/api/auth/callback,http://localhost:5173/api/auth/callback",
        ).split(",")
        if u.strip()
    }

    seed = json.loads((Path(__file__).parent / "seed.json").read_text())
    orgs = {o["id"]: o for o in seed["organizations"]}
    users = {u["id"]: u for u in seed["users"]}

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    kid = "dev-idp-" + secrets.token_hex(4)
    jwk = json.loads(RSAAlgorithm.to_jwk(private_key.public_key()))
    jwk.update({"kid": kid, "use": "sig", "alg": "RS256"})

    codes: dict[str, dict] = {}  # code -> {user_id, expires}
    refresh_tokens: dict[str, dict] = {}  # token -> {user_id, sid}

    app = FastAPI(title="dev-idp")

    def invalid_grant(desc: str) -> JSONResponse:
        return JSONResponse({"error": "invalid_grant", "error_description": desc}, status_code=400)

    def issue(user: dict, sid: str) -> dict:
        now = int(time.time())
        claims = {"iss": issuer, "sub": user["id"], "sid": sid, "iat": now, "exp": now + access_ttl}
        if user["organization_id"]:
            claims["org_id"] = user["organization_id"]
            claims["role"] = user["role"]
        token = jwt.encode(claims, private_key, algorithm="RS256", headers={"kid": kid})
        refresh = "rt_" + secrets.token_urlsafe(32)
        refresh_tokens[refresh] = {"user_id": user["id"], "sid": sid}
        return {
            "user": {k: user[k] for k in ("id", "email", "first_name", "last_name")},
            "organization_id": user["organization_id"],
            "access_token": token,
            "refresh_token": refresh,
        }

    @app.get("/healthz")
    def healthz():
        return {"status": "ok"}

    @app.get("/user_management/authorize")
    def authorize(
        client_id_: str = Query(alias="client_id", default=""),
        redirect_uri: str = "",
        response_type: str = "code",
        state: str = "",
        provider: str = "authkit",
    ):
        if client_id_ != client_id or response_type != "code":
            return JSONResponse({"error": "invalid_request"}, status_code=400)
        if redirect_uri not in redirect_uris:
            return JSONResponse(
                {"error": "invalid_redirect_uri", "error_description": "redirect_uri not allowed"},
                status_code=400,
            )
        items = []
        for u in users.values():
            q = urlencode({"user_id": u["id"], "redirect_uri": redirect_uri, "state": state})
            org = orgs[u["organization_id"]]["name"] if u["organization_id"] else "no organization"
            items.append(
                f'<li><a href="/dev/pick?{escape(q)}">{escape(u["email"])}</a> '
                f'({escape(org)}, {escape(u["role"] or "-")})</li>'
            )
        return HTMLResponse(
            "<!doctype html><title>dev-idp</title><h1>Sign in (dev IdP)</h1><ul>"
            + "".join(items)
            + "</ul>"
        )

    @app.get("/dev/pick")
    def pick(user_id: str, redirect_uri: str, state: str = ""):
        if redirect_uri not in redirect_uris or user_id not in users:
            return JSONResponse({"error": "invalid_request"}, status_code=400)
        code = "code_" + secrets.token_urlsafe(24)
        codes[code] = {"user_id": user_id, "expires": time.time() + CODE_TTL}
        sep = "&" if "?" in redirect_uri else "?"
        return RedirectResponse(redirect_uri + sep + urlencode({"code": code, "state": state}), status_code=302)

    @app.post("/user_management/authenticate")
    async def authenticate(request: Request):
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            return JSONResponse({"error": "invalid_request"}, status_code=400)
        if body.get("client_id") != client_id or not secrets_match(body.get("client_secret", ""), client_secret):
            return JSONResponse({"error": "invalid_client"}, status_code=401)
        grant = body.get("grant_type")
        if grant == "authorization_code":
            entry = codes.pop(str(body.get("code", "")), None)
            if not entry or entry["expires"] < time.time():
                return invalid_grant("The code is invalid or has expired.")
            return issue(users[entry["user_id"]], "session_" + secrets.token_hex(8))
        if grant == "refresh_token":
            entry = refresh_tokens.pop(str(body.get("refresh_token", "")), None)
            if not entry:
                return invalid_grant("The refresh token is invalid or has been used.")
            return issue(users[entry["user_id"]], entry["sid"])
        return JSONResponse({"error": "unsupported_grant_type"}, status_code=400)

    @app.get("/organizations/{org_id}")
    def get_organization(org_id: str, authorization: str = Header(default="")):
        if not secrets_match(authorization, f"Bearer {client_secret}"):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        org = orgs.get(org_id)
        if not org:
            return JSONResponse({"error": "not_found"}, status_code=404)
        return {"id": org["id"], "name": org["name"]}

    @app.get("/sso/jwks/{cid}")
    def jwks(cid: str):
        if cid != client_id:
            return JSONResponse({"error": "not_found"}, status_code=404)
        return {"keys": [jwk]}

    @app.post("/dev/revoke")
    def revoke(email: str):
        ids = {u["id"] for u in users.values() if u["email"] == email}
        for t in [t for t, e in refresh_tokens.items() if e["user_id"] in ids]:
            del refresh_tokens[t]
        return {"revoked_for": sorted(ids)}

    return app


app = create_app()
