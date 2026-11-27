"""Test-only IdP signing material: one RSA keypair per test session, a token signer and a JWKS handler."""

import functools
import json
import time
from collections.abc import Callable

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

API_BASE = "http://idp.test"
CLIENT_ID = "client_test"
API_KEY = "sk_test_secret"
ISSUER = f"{API_BASE}/user_management/{CLIENT_ID}"
JWKS_URL = f"{API_BASE}/sso/jwks/{CLIENT_ID}"
KID = "test-kid-1"


@functools.cache
def private_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def jwks() -> dict:
    jwk = json.loads(RSAAlgorithm.to_jwk(private_key().public_key()))
    jwk.update(kid=KID, use="sig", alg="RS256")
    return {"keys": [jwk]}


def make_token(*, kid: str = KID, algorithm: str = "RS256", key=None, **claims) -> str:
    """Sign an access token like dev-idp does. A claim passed as None is omitted."""
    now = int(time.time())
    body = {
        "iss": ISSUER,
        "sub": "user_alice",
        "sid": "idp_sess_1",
        "org_id": "org_acme",
        "role": "admin",
        "iat": now,
        "exp": now + 300,
    }
    body.update(claims)
    body = {k: v for k, v in body.items() if v is not None}
    signing_key = key if key is not None else private_key()
    return jwt.encode(body, signing_key, algorithm=algorithm, headers={"kid": kid})


def jwks_handler(request: httpx.Request) -> httpx.Response:
    if request.url.path == f"/sso/jwks/{CLIENT_ID}":
        return httpx.Response(200, json=jwks())
    return httpx.Response(404)


def jwks_fetch(handler: Callable[[httpx.Request], httpx.Response] = jwks_handler):
    """A TokenVerifier `fetch` backed by an httpx MockTransport (no network)."""

    def _fetch(url: str) -> dict:
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            r = client.get(url)
            r.raise_for_status()
            return r.json()

    return _fetch
