import dataclasses
from collections.abc import Callable

import httpx
import pytest
from fastapi.testclient import TestClient
from prometheus_client import CollectorRegistry

from app.main import create_app
from app.settings import Settings

MODEL_70B = {
    "id": "parasail-llama-3.1-70b-instruct",
    "object": "model",
    "owned_by": "parasail",
    "context_length": 131072,
    "capabilities": ["chat", "tool_use"],
    "pricing": {"input_per_mtok_usd": 0.4, "output_per_mtok_usd": 0.8},
}

BASE_SETTINGS = Settings(
    parasail_base_url="http://upstream.test",
    parasail_api_key="psk-test-secret",
    faults_enabled=False,
    prometheus_public_url=None,
    metrics_port=None,
    log_level="INFO",
)


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def make_client():
    stack: list[TestClient] = []

    def _make(handler: Callable[[httpx.Request], httpx.Response], **overrides):
        registry = CollectorRegistry()
        settings = dataclasses.replace(BASE_SETTINGS, **overrides)
        app = create_app(settings, registry=registry, transport=httpx.MockTransport(handler))
        client = TestClient(app)
        client.__enter__()  # runs the app lifespan
        stack.append(client)
        return client, registry

    yield _make
    for c in stack:
        c.__exit__(None, None, None)


from tests.db_fixtures import app_dsn, app_pool, migrated_db, owner_dsn  # noqa: E402,F401
