import pytest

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
