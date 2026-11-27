import asyncio
import time

import jwt
import pytest

from app.auth.tokens import Claims, TokenVerifier
from tests.auth_fixtures import ISSUER, JWKS_URL, jwks_fetch, make_token


@pytest.fixture
def verifier() -> TokenVerifier:
    return TokenVerifier(JWKS_URL, ISSUER, fetch=jwks_fetch())


def test_verify_ok(verifier):
    exp = int(time.time()) + 120
    claims = verifier.verify(make_token(exp=exp))
    assert claims == Claims(sub="user_alice", sid="idp_sess_1", org_ext_id="org_acme", role="admin", exp=exp)


def test_verify_org_less_user(verifier):
    claims = verifier.verify(make_token(org_id=None, role=None))
    assert claims.org_ext_id is None and claims.role == "member"


def test_expired_rejected(verifier):
    with pytest.raises(jwt.InvalidTokenError):
        verifier.verify(make_token(exp=int(time.time()) - 60))


def test_missing_exp_rejected(verifier):
    with pytest.raises(jwt.InvalidTokenError):
        verifier.verify(make_token(exp=None))


def test_wrong_issuer_rejected(verifier):
    with pytest.raises(jwt.InvalidTokenError):
        verifier.verify(make_token(iss="http://evil.test/user_management/client_test"))


def test_hs256_rejected(verifier):
    with pytest.raises(jwt.InvalidTokenError):
        verifier.verify(make_token(algorithm="HS256", key="x" * 32))


def test_unknown_kid_rejected(verifier):
    with pytest.raises(jwt.InvalidTokenError):
        verifier.verify(make_token(kid="someone-else"))


def test_garbage_token_rejected(verifier):
    with pytest.raises(jwt.InvalidTokenError):
        verifier.verify("not.a.jwt")


@pytest.mark.anyio
async def test_averify_does_not_block_event_loop():
    base_fetch = jwks_fetch()

    def slow_fetch(url: str) -> dict:
        time.sleep(0.3)  # a slow JWKS endpoint, fetched with blocking I/O
        return base_fetch(url)

    verifier = TokenVerifier(JWKS_URL, ISSUER, fetch=slow_fetch)
    ticks = 0
    done = asyncio.Event()

    async def ticker():
        nonlocal ticks
        while not done.is_set():
            ticks += 1
            await asyncio.sleep(0.01)

    task = asyncio.create_task(ticker())
    try:
        claims = await verifier.averify(make_token())
    finally:
        done.set()
        await task
    assert claims.sub == "user_alice"
    assert ticks >= 10  # the loop kept running during the 0.3 s fetch


@pytest.mark.anyio
async def test_averify_concurrent_cold_cache():
    fetches = []
    base_fetch = jwks_fetch()

    def counting_fetch(url: str) -> dict:
        fetches.append(url)
        time.sleep(0.05)
        return base_fetch(url)

    verifier = TokenVerifier(JWKS_URL, ISSUER, fetch=counting_fetch)
    results = await asyncio.gather(*(verifier.averify(make_token()) for _ in range(5)))
    assert all(c.sub == "user_alice" for c in results)
    assert len(fetches) == 1  # serialised: one fetch fills the cache for the rest
