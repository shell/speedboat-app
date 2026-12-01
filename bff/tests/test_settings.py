import base64

import pytest

from app.keys.crypto import DEV_KEY_ENCRYPTION_KEY
from app.settings import Settings


def test_defaults():
    s = Settings.from_env({})
    assert s.parasail_base_url == "http://localhost:3001"
    assert not hasattr(s, "parasail_api_key")
    assert s.faults_enabled is False and s.prometheus_public_url is None
    assert s.metrics_port == 9464 and s.log_level == "INFO"


@pytest.mark.parametrize("raw,expected", [("true", True), ("1", True), ("false", False), ("", False)])
def test_faults_flag(raw, expected):
    assert Settings.from_env({"BFF_ENABLE_FAULTS": raw}).faults_enabled is expected


def test_metrics_port_zero_disables():
    assert Settings.from_env({"METRICS_PORT": "0"}).metrics_port is None


def test_auth_defaults():
    s = Settings.from_env({})
    assert s.database_url == "postgresql://app_user:app_user@localhost:5433/speedboat"
    assert s.app_public_url == "http://localhost:8080"
    assert s.cookie_secure is False and s.session_ttl_s == 43200
    assert s.key_encryption_key == DEV_KEY_ENCRYPTION_KEY
    assert DEV_KEY_ENCRYPTION_KEY not in repr(s)


def test_auth_env_overrides():
    s = Settings.from_env(
        {
            "APP_PUBLIC_URL": "https://app.test/",
            "COOKIE_SECURE": "true",
            "KEY_ENCRYPTION_KEY": base64.b64encode(b"k" * 32).decode(),
            "SESSION_TTL_S": "60",
        }
    )
    assert s.app_public_url == "https://app.test"
    assert s.cookie_secure is True and s.session_ttl_s == 60


def test_metrics_addr_default_and_override():
    assert Settings.from_env({}).metrics_addr == "0.0.0.0"
    assert Settings.from_env({"METRICS_ADDR": "::"}).metrics_addr == "::"


def test_dev_kek_with_secure_cookie_fails_fast():
    with pytest.raises(ValueError, match="dev KEY_ENCRYPTION_KEY"):
        Settings.from_env({"COOKIE_SECURE": "true"})


def test_real_kek_with_secure_cookie_ok():
    key = base64.b64encode(b"k" * 32).decode()
    assert Settings.from_env({"COOKIE_SECURE": "true", "KEY_ENCRYPTION_KEY": key}).cookie_secure
