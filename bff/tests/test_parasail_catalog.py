from uuid import uuid4

import httpx
import pytest

from app.auth.identity import OrgKey
from app.parasail import Catalogs, ModelCatalog, ParasailClient, Pricing
from conftest import MODEL_70B

MID = MODEL_70B["id"]


def build(handler, clock=lambda: 0.0):
    client = httpx.AsyncClient(base_url="http://upstream.test", transport=httpx.MockTransport(handler))
    up = ParasailClient(client)
    return ModelCatalog(up, "psk-test-secret", clock=clock)


@pytest.mark.anyio
async def test_knows_known_and_unknown():
    cat = build(lambda r: httpx.Response(200, json={"data": [MODEL_70B]}))
    await cat.refresh()
    assert cat.knows(MID) is True
    assert cat.knows("x") is False
    assert cat.pricing_for(MID) == Pricing(0.4, 0.8)


@pytest.mark.anyio
async def test_pricing_missing_is_none():
    cat = build(lambda r: httpx.Response(200, json={"data": [{"id": "m1"}]}))
    await cat.refresh()
    assert cat.knows("m1") is True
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
    assert len(calls) == 1 and cat.knows(MID) is True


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
    assert cat.knows(MID) is False


@pytest.mark.anyio
async def test_malformed_pricing_is_skipped():
    models = [
        {"id": "bad1", "pricing": {"input_per_mtok_usd": "abc"}},
        {"id": "bad2", "pricing": "free"},
        {"no_id": True},
        MODEL_70B,
    ]
    cat = build(lambda r: httpx.Response(200, json={"data": models}))
    await cat.refresh()
    assert cat.knows("bad1") is True and cat.pricing_for("bad1") is None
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
    assert cat.knows(MID) is False
    assert any(r.getMessage() == "catalog.refresh_failed" for r in caplog.records)


@pytest.mark.anyio
async def test_refresh_returns_body_unchanged_and_loads_catalog():
    body = {"object": "list", "data": [MODEL_70B], "extra": 1}
    cat = build(lambda r: httpx.Response(200, json=body))
    assert await cat.refresh() == body
    assert cat.knows(MID) is True


@pytest.mark.anyio
async def test_refresh_propagates_429_but_ensure_loaded_swallows_it(caplog):
    from app.errors import ApiError

    cat = build(lambda r: httpx.Response(429, text="slow down"))
    with pytest.raises(ApiError) as ei:
        await cat.refresh()
    assert ei.value.type == "rate_limited"
    with caplog.at_level("WARNING", logger="bff"):
        await cat.ensure_loaded()
    assert cat.knows(MID) is False
    assert any(r.getMessage() == "catalog.refresh_failed" for r in caplog.records)


@pytest.mark.anyio
async def test_catalogs_are_per_key():
    seen = []

    def h(req):
        seen.append(req.headers["authorization"])
        return httpx.Response(200, json={"data": [MODEL_70B]})

    client = httpx.AsyncClient(base_url="http://upstream.test", transport=httpx.MockTransport(h))
    models = []
    catalogs = Catalogs(ParasailClient(client), on_model=models.append)
    k1, k2 = OrgKey(uuid4(), "psk-one"), OrgKey(uuid4(), "psk-two")
    assert catalogs.for_key(k1) is catalogs.for_key(k1)
    assert catalogs.for_key(k1) is not catalogs.for_key(k2)
    await catalogs.for_key(k1).ensure_loaded()
    await catalogs.for_key(k2).ensure_loaded()
    await catalogs.for_key(k1).ensure_loaded()  # cached
    assert seen == ["Bearer psk-one", "Bearer psk-two"]
    assert models == [MID, MID]  # on_model fires per model, per catalog
    catalogs.drop(k1.key_id)
    await catalogs.for_key(k1).ensure_loaded()
    assert seen == ["Bearer psk-one", "Bearer psk-two", "Bearer psk-one"]
    catalogs.drop(uuid4())  # unknown id is a no-op
