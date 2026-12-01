import pytest

from app.auth.passwords import DUMMY_HASH, hash_password, verify_password


def test_round_trip():
    h = hash_password("correct horse")
    assert h.startswith("scrypt$16384$8$1$")
    assert verify_password("correct horse", h)
    assert not verify_password("wrong horse", h)


def test_same_password_gets_a_new_salt():
    assert hash_password("x") != hash_password("x")


@pytest.mark.parametrize("stored", ["", "plain", "bcrypt$1$2$3$a$b", "scrypt$x$8$1$AAAA$AAAA", "scrypt$16384$8$1$!!$!!"])
def test_malformed_stored_value_is_false_not_an_error(stored):
    assert verify_password("anything", stored) is False


def test_dummy_hash_matches_nothing_obvious():
    assert not verify_password("", DUMMY_HASH)
    assert not verify_password("speedboat", DUMMY_HASH)
