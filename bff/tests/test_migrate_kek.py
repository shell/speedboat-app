import pytest

from app.db.migrate import check_kek, seed_password
from app.db.seed_dev import DEFAULT_DEV_PASSWORD
from app.keys.crypto import DEV_KEY_ENCRYPTION_KEY


def test_unset_kek_with_secure_cookie_refused():
    with pytest.raises(SystemExit, match="dev KEY_ENCRYPTION_KEY with COOKIE_SECURE"):
        check_kek({"COOKIE_SECURE": "true"})


def test_dev_kek_with_secure_cookie_refused():
    with pytest.raises(SystemExit, match="dev KEY_ENCRYPTION_KEY with COOKIE_SECURE"):
        check_kek({"COOKIE_SECURE": "1", "KEY_ENCRYPTION_KEY": DEV_KEY_ENCRYPTION_KEY})


def test_real_kek_with_secure_cookie_ok():
    check_kek({"COOKIE_SECURE": "true", "KEY_ENCRYPTION_KEY": "real-key"})


def test_unset_kek_without_secure_cookie_ok():
    check_kek({})
    check_kek({"COOKIE_SECURE": "false"})


def test_default_seed_password_with_secure_cookie_refused():
    with pytest.raises(SystemExit, match="default DEV_SEED_PASSWORD"):
        seed_password({"COOKIE_SECURE": "true"})
    with pytest.raises(SystemExit, match="default DEV_SEED_PASSWORD"):
        seed_password({"COOKIE_SECURE": "true", "DEV_SEED_PASSWORD": DEFAULT_DEV_PASSWORD})


def test_seed_password_locally_defaults_and_overrides():
    assert seed_password({}) == DEFAULT_DEV_PASSWORD
    assert seed_password({"COOKIE_SECURE": "true", "DEV_SEED_PASSWORD": "s3cret"}) == "s3cret"
