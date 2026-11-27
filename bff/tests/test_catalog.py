import httpx
import pytest
from prometheus_client import CollectorRegistry

from app.catalog import ModelCatalog, Pricing
from app.obs.metrics import Metrics
from app.upstream import UpstreamClient
from conftest import MODEL_70B

MID = MODEL_70B["id"]


def build(handler, clock=lambda: 0.0):
    client = httpx.AsyncClient(base_url="http://upstream.test", transport=httpx.MockTransport(handler))
    up = UpstreamClient(client, "psk-test-secret", Metrics(CollectorRegistry()))
    return ModelCatalog(up, clock=clock)


def test_label_for_known_and_unknown():
    cat = build(lambda r: httpx.Response(200, json={}))
    cat.update([MODEL_70B])
    assert cat.label_for(MID) == MID
    assert cat.label_for("x") == "other"
    assert cat.pricing_for(MID) == Pricing(0.4, 0.8)


def test_pricing_missing_is_none():
    cat = build(lambda r: httpx.Response(200, json={}))
    cat.update([{"id": "m1"}])
    assert cat.label_for("m1") == "m1"
    assert cat.pricing_for("m1") is None


@pytest.mark.anyio
async def test_ensure_loaded_caches_within_ttl():
    calls = []

    def h(req):
        calls.append(req)
        return httpx.Response(200, json={"data": [MODEL_70B]})

    cat = build(h)
    await cat.ensure_loaded()
    await cat.ensure_loaded()
    assert len(calls) == 1 and cat.label_for(MID) == MID


@pytest.mark.anyio
async def test_ensure_loaded_refreshes_after_ttl():
    calls = []
    now = [0.0]

    def h(req):
        calls.append(req)
        return httpx.Response(200, json={"data": [MODEL_70B]})

    cat = build(h, clock=lambda: now[0])
    await cat.ensure_loaded()
    now[0] = 301
    await cat.ensure_loaded()
    assert len(calls) == 2


@pytest.mark.anyio
async def test_refresh_failure_keeps_running():
    cat = build(lambda r: httpx.Response(503, text="down"))
    await cat.ensure_loaded()
    assert cat.label_for(MID) == "other"


def test_malformed_pricing_is_skipped():
    cat = build(lambda r: httpx.Response(200, json={}))
    cat.update([
        {"id": "bad1", "pricing": {"input_per_mtok_usd": "abc"}},
        {"id": "bad2", "pricing": "free"},
        {"no_id": True},
        MODEL_70B,
    ])
    assert cat.label_for("bad1") == "bad1" and cat.pricing_for("bad1") is None
    assert cat.pricing_for("bad2") is None
    assert cat.pricing_for(MID) == Pricing(0.4, 0.8)


@pytest.mark.anyio
@pytest.mark.parametrize("response", [
    httpx.Response(200, json={"object": "list"}),
    httpx.Response(200, json={"data": "nope"}),
    httpx.Response(200, text="<html>"),
])
async def test_refresh_with_unexpected_body_never_raises(response, caplog):
    cat = build(lambda r: response)
    with caplog.at_level("WARNING", logger="bff"):
        await cat.ensure_loaded()
    assert cat.label_for(MID) == "other"
    assert any(r.getMessage() == "catalog.refresh_failed" for r in caplog.records)
