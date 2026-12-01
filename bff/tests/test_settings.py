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
    assert s.workos_api_base_url == "http://localhost:8081"
    assert s.workos_authorize_base_url == "http://localhost:8081"
    assert s.workos_client_id == "client_dev" and s.workos_api_key == "sk_dev_secret"
    assert s.workos_issuer == "http://localhost:8081/user_management/client_dev"
    assert s.app_public_url == "http://localhost:8080"
    assert s.cookie_secure is False and s.session_ttl_s == 43200
    assert s.key_encryption_key == DEV_KEY_ENCRYPTION_KEY
    assert "sk_dev_secret" not in repr(s) and DEV_KEY_ENCRYPTION_KEY not in repr(s)


def test_auth_env_overrides():
    s = Settings.from_env(
        {
            "WORKOS_API_BASE_URL": "http://dev-idp:8081",
            "WORKOS_AUTHORIZE_BASE_URL": "http://localhost:8081",
            "WORKOS_CLIENT_ID": "client_x",
            "COOKIE_SECURE": "true",
            "KEY_ENCRYPTION_KEY": base64.b64encode(b"k" * 32).decode(),
            "SESSION_TTL_S": "60",
        }
    )
    assert s.workos_issuer == "http://dev-idp:8081/user_management/client_x"
    assert s.workos_authorize_base_url == "http://localhost:8081"
    assert s.cookie_secure is True and s.session_ttl_s == 60
    assert Settings.from_env({"WORKOS_ISSUER": "http://i.test/x"}).workos_issuer == "http://i.test/x"


def test_dev_kek_with_https_idp_fails_fast():
    with pytest.raises(ValueError, match="dev KEY_ENCRYPTION_KEY with a non-dev IdP"):
        Settings.from_env({"WORKOS_API_BASE_URL": "https://api.workos.com"})
    real_kek = base64.b64encode(b"k" * 32).decode()
    s = Settings.from_env({"WORKOS_API_BASE_URL": "https://api.workos.com", "KEY_ENCRYPTION_KEY": real_kek})
    assert s.workos_issuer == "https://api.workos.com/user_management/client_dev"


def test_empty_workos_issuer_is_derived():
    s = Settings.from_env({"WORKOS_API_BASE_URL": "http://dev-idp:8081", "WORKOS_ISSUER": ""})
    assert s.workos_issuer == "http://dev-idp:8081/user_management/client_dev"


@pytest.mark.parametrize(
    "extra,match",
    [
        ({"WORKOS_AUTHORIZE_BASE_URL": "http://localhost:8081"}, "WORKOS_AUTHORIZE_BASE_URL"),
        ({"WORKOS_ISSUER": "http://api.workos.com/user_management/c"}, "WORKOS_ISSUER"),
    ],
)
def test_https_idp_requires_https_authorize_and_issuer(extra, match):
    real_kek = base64.b64encode(b"k" * 32).decode()
    env = {"WORKOS_API_BASE_URL": "https://api.workos.com", "KEY_ENCRYPTION_KEY": real_kek, **extra}
    with pytest.raises(ValueError, match=match):
        Settings.from_env(env)


def test_metrics_addr_default_and_override():
    assert Settings.from_env({}).metrics_addr == "0.0.0.0"
    assert Settings.from_env({"METRICS_ADDR": "::"}).metrics_addr == "::"


def test_dev_kek_with_secure_cookie_fails_fast():
    with pytest.raises(ValueError, match="dev KEY_ENCRYPTION_KEY"):
        Settings.from_env({"COOKIE_SECURE": "true"})


def test_real_kek_with_secure_cookie_ok():
    key = base64.b64encode(b"k" * 32).decode()
    assert Settings.from_env({"COOKIE_SECURE": "true", "KEY_ENCRYPTION_KEY": key}).cookie_secure
