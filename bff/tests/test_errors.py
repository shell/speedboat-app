import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.error_handlers import error_response, validation_message
from app.errors import ApiError, ErrorType, error_body
from app.main import create_app
from app.obs.request_id import request_id_var
from app.settings import Settings

BFF_DIR = Path(__file__).resolve().parent.parent


def test_error_body_shape():
    body = error_body(ApiError("rate_limited", 429, "m", True), "rid12345")
    assert body == {"error": {"type": "rate_limited", "code": 429, "message": "m", "request_id": "rid12345", "retryable": True}}


def test_error_response_carries_status_and_envelope():
    err = ApiError("rate_limited", 429, "slow down", True)
    token = request_id_var.set("rid-unit-1")
    try:
        response = error_response(err)
    finally:
        request_id_var.reset(token)
    assert response.status_code == err.status
    assert json.loads(response.body) == error_body(err, "rid-unit-1")


def test_unknown_route_uses_envelope():
    r = TestClient(create_app(Settings.from_env({"METRICS_PORT": "0"}))).get("/nope")
    assert r.status_code == 404 and r.json()["error"]["type"] == "not_found"


def test_healthz():
    r = TestClient(create_app(Settings.from_env({}))).get("/healthz")
    assert r.json() == {"status": "ok"}


def test_validation_message_prefixes_field_path():
    assert validation_message([{"loc": ("body", "top_p"), "msg": "Input should be greater than 0"}]) == (
        "top_p: Input should be greater than 0"
    )
    assert validation_message([{"loc": ("body",), "msg": "Field required"}]) == "Field required"
    assert validation_message([]) == "Invalid request."



@pytest.mark.parametrize("module", ["app.errors", "app.parasail", "app.chat.stream"])
def test_module_does_not_import_web_framework(module):
    code = (
        f"import sys, {module}; "
        "loaded = sorted({n.split('.')[0] for n in sys.modules} & {'fastapi', 'starlette', 'pydantic'}); "
        "print(','.join(loaded)); "
        "print(','.join(sorted(n for n in sys.modules if n == 'app' or n.startswith('app.'))))"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=BFF_DIR,
        env={**os.environ, "PYTHONPATH": str(BFF_DIR)},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    frameworks, app_modules = result.stdout.splitlines()
    assert frameworks == ""
    if module == "app.errors":
        # The error vocabulary must stay a leaf: no imports from any other app module.
        assert app_modules == "app,app.errors"


def test_error_type_vocabulary_is_the_public_contract():
    assert {t.value for t in ErrorType} == {
        "invalid_request",
        "not_found",
        "model_not_found",
        "rate_limited",
        "unauthenticated",
        "forbidden",
        "org_key_missing",
        "org_key_rejected",
        "model_not_available",
        "auth_unavailable",
        "upstream_unavailable",
        "upstream_unreachable",
        "upstream_dropped",
        "internal_error",
    }


def test_error_type_serializes_as_plain_string():
    out = json.dumps(error_body(ApiError(ErrorType.RATE_LIMITED, 429, "m", True), "rid"))
    assert '"type": "rate_limited"' in out
