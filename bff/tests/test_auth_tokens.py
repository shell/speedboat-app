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
