import dataclasses

import httpx
import pytest
from starlette.requests import Request

from app.http_utils.constants import SIMULATE_HEADER
from app.routes.deps import get_faults, get_settings
from conftest import BASE_SETTINGS


def _handler(_: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={"data": []})


def test_overridden_settings_reach_config_route(make_client):
    client, _ = make_client(_handler)
    overridden = dataclasses.replace(
        BASE_SETTINGS, faults_enabled=True, prometheus_public_url="http://prom.test"
    )
    client.app.dependency_overrides[get_settings] = lambda: overridden
    body = client.get("/api/config").json()
    assert body["faults_enabled"] is True
    assert body["dashboard_url"] is not None


@pytest.mark.anyio
async def test_get_faults_ignores_headers_when_disabled():
    request = Request({"type": "http", "headers": [(SIMULATE_HEADER.lower().encode(), b"503")]})
    faults = await get_faults(request, dataclasses.replace(BASE_SETTINGS, faults_enabled=False))
    assert faults.simulate is None and faults.drop_after is None


@pytest.mark.anyio
async def test_get_faults_reads_headers_when_enabled():
    request = Request({"type": "http", "headers": [(SIMULATE_HEADER.lower().encode(), b"503")]})
    faults = await get_faults(request, dataclasses.replace(BASE_SETTINGS, faults_enabled=True))
    assert faults.simulate == 503
