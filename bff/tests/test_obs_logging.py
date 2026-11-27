import logging

from app.obs.logging import configure_logging


def test_uvicorn_access_log_stays_off_after_configure():
    """ObservabilityMiddleware writes the access line (http.request); uvicorn's copy would duplicate it."""
    access = logging.getLogger("uvicorn.access")
    access.propagate = True  # as if something had re-enabled it

    configure_logging("INFO")

    assert access.propagate is False
    assert access.handlers == []


def test_uvicorn_server_logs_go_through_the_json_handler():
    configure_logging("INFO")

    for name in ("uvicorn", "uvicorn.error"):
        lg = logging.getLogger(name)
        assert lg.propagate is True
        assert lg.handlers == []
