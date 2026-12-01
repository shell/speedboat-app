import pytest

from app.db.migrate import check_kek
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

