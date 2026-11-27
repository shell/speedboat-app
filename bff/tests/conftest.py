import dataclasses
from collections.abc import Callable
from uuid import UUID

import httpx
import pytest
from fastapi.testclient import TestClient
from prometheus_client import CollectorRegistry

from fastapi import Request

from app.auth.identity import Identity, OrgKey
from app.main import create_app
from app.routes.deps import get_identity, get_org_key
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
    faults_enabled=False,
    prometheus_public_url=None,
    metrics_port=None,
    log_level="INFO",
    app_public_url="http://testserver",
)


ACME_ORG = UUID("00000000-0000-0000-0000-0000000000a0")
ALICE = Identity(
    user_id=UUID("00000000-0000-0000-0000-0000000000a1"),
    org_id=ACME_ORG,
    role="admin",
    email="alice@acme.test",
    org_name="Acme",
)
BOB = Identity(
    user_id=UUID("00000000-0000-0000-0000-0000000000b1"),
    org_id=ACME_ORG,
    role="member",
    email="bob@acme.test",
    org_name="Acme",
)
ACME_KEY = OrgKey(UUID("00000000-0000-0000-0000-0000000000c1"), "psk-test-secret")


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def make_client():
    stack: list[TestClient] = []

    def _make(
        handler: Callable[[httpx.Request], httpx.Response],
        *,
        identity: Identity | None = ALICE,
        key: OrgKey | None = ACME_KEY,
        idp_transport: httpx.AsyncBaseTransport | None = None,
        **overrides,
    ):
        """`identity=None` / `key=None` install no override, so the real dependency runs."""
        registry = CollectorRegistry()
        settings = dataclasses.replace(BASE_SETTINGS, **overrides)
        app = create_app(
            settings,
            registry=registry,
            transport=httpx.MockTransport(handler),
            idp_transport=idp_transport,
        )
        if identity is not None:

            async def _identity(request: Request) -> Identity:
                request.state.identity = identity  # what the real get_identity does
                return identity

            app.dependency_overrides[get_identity] = _identity
        if key is not None:
            app.dependency_overrides[get_org_key] = lambda: key
        client = TestClient(app, headers={"Origin": "http://testserver"})
        client.__enter__()  # runs the app lifespan
        stack.append(client)
        return client, registry

    yield _make
    for c in stack:
        c.__exit__(None, None, None)


from tests.db_fixtures import app_dsn, app_pool, migrated_db, owner_dsn  # noqa: E402,F401
