import httpx
import pytest

from app.errors import ApiError
from app.parasail import ParasailClient
from app.parasail.constants import DEFAULT_LIMITS, DEFAULT_TIMEOUT

KEY = "psk-a-b"


def make(handler, *, request_id=None, results=None):
    http = httpx.AsyncClient(base_url="http://upstream.test", transport=httpx.MockTransport(handler))
    kwargs = {}
    if request_id is not None:
        kwargs["request_id"] = request_id
    if results is not None:
        def record(endpoint, status, seconds):
            # Response time is reported for every response and never for a transport failure.
            assert (seconds is None) == (status == "error")
            assert seconds is None or seconds >= 0
            results.append((endpoint, status))

        kwargs["on_result"] = record
    return ParasailClient(http, **kwargs)


@pytest.mark.anyio
async def test_models_success_reports_200():
    results = []
    client = make(lambda r: httpx.Response(200, json={"data": []}), results=results)
    await client.get_models(api_key=KEY)
    assert results == [("models", "200")]


@pytest.mark.anyio
async def test_models_429_reports_429():
    results = []
    client = make(lambda r: httpx.Response(429, json={}), results=results)
    with pytest.raises(ApiError):
        await client.get_models(api_key=KEY)
    assert results == [("models", "429")]


@pytest.mark.anyio
async def test_chat_transport_error_reports_error():
    def handler(request):
        raise httpx.ConnectError("boom")

    results = []
    client = make(handler, results=results)
    with pytest.raises(ApiError):
        await client.open_chat_stream({"model": "m", "messages": []}, api_key=KEY)
    assert results == [("chat", "error")]


@pytest.mark.anyio
async def test_request_id_header_forwarded_when_present():
    seen = []

    def handler(request):
        seen.append(request.headers)
        return httpx.Response(200, json={"data": []})

    await make(handler, request_id=lambda: "rid-1").get_models(api_key=KEY)
    assert seen[0]["X-Request-ID"] == "rid-1"
    assert seen[0]["Authorization"] == f"Bearer {KEY}"


@pytest.mark.anyio
async def test_request_id_header_absent_when_none():
    seen = []

    def handler(request):
        seen.append(request.headers)
        return httpx.Response(200, json={"data": []})

    await make(handler, request_id=lambda: None).get_models(api_key=KEY)
    assert "X-Request-ID" not in seen[0]


class _FailingBody(httpx.AsyncByteStream):
    async def __aiter__(self):
        raise httpx.ReadError("connection dropped mid-body")
        yield b""  # pragma: no cover


@pytest.mark.anyio
async def test_chat_error_body_read_failure_is_unreachable_and_reported_once():
    results = []
    client = make(lambda r: httpx.Response(500, stream=_FailingBody()), results=results)
    with pytest.raises(ApiError) as exc:
        await client.open_chat_stream({"model": "m", "messages": []}, api_key=KEY)
    assert exc.value.type == "upstream_unreachable"
    assert results == [("chat", "500")]


@pytest.mark.anyio
async def test_models_json_error_body_maps_and_reports_once():
    results = []
    body = {"detail": {"error": {"type": "model_not_found", "message": "no such model"}}}
    client = make(lambda r: httpx.Response(404, json=body), results=results)
    with pytest.raises(ApiError) as exc:
        await client.get_models(api_key=KEY)
    assert exc.value.type == "model_not_found"
    assert results == [("models", "404")]


@pytest.mark.anyio
async def test_raising_result_hook_closes_streamed_response_and_propagates():
    closed = []

    class Body(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"data: [DONE]\n\n"

        async def aclose(self):
            closed.append(True)

    def handler(request):
        return httpx.Response(200, stream=Body(), headers={"content-type": "text/event-stream"})

    def hook(endpoint, status, seconds):
        raise RuntimeError("hook failed")

    http = httpx.AsyncClient(base_url="http://upstream.test", transport=httpx.MockTransport(handler))
    client = ParasailClient(http, on_result=hook)
    with pytest.raises(RuntimeError, match="hook failed"):
        await client.open_chat_stream({"model": "m", "messages": []}, api_key=KEY)
    assert closed == [True]


@pytest.mark.anyio
async def test_create_builds_client_against_base_url():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"data": []})

    client = ParasailClient.create(
        "http://upstream.test", transport=httpx.MockTransport(handler)
    )
    await client.get_models(api_key=KEY)
    assert str(seen[0].url).startswith("http://upstream.test")
    assert seen[0].url.path == "/v1/models"
    await client.aclose()


@pytest.mark.anyio
async def test_create_uses_parasail_timeout():
    client = ParasailClient.create("http://upstream.test")
    assert client._client.timeout == DEFAULT_TIMEOUT
    await client.aclose()


@pytest.mark.anyio
async def test_create_sets_connection_pool_limits(monkeypatch):
    seen = {}
    real_async_client = httpx.AsyncClient

    def spy(*args, **kwargs):
        seen.update(kwargs)
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", spy)
    client = ParasailClient.create("http://upstream.test")
    assert seen["limits"] == DEFAULT_LIMITS
    await client.aclose()


@pytest.mark.anyio
async def test_aclose_closes_owned_client():
    client = ParasailClient.create("http://upstream.test")
    await client.aclose()
    assert client._client.is_closed


@pytest.mark.anyio
async def test_each_call_sends_its_own_key():
    seen = []

    def handler(request):
        seen.append(request.headers["Authorization"])
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": []})
        return httpx.Response(200, stream=httpx.ByteStream(b"data: [DONE]\n\n"))

    client = make(handler)
    await client.get_models(api_key="psk-a-b")
    await client.get_models(api_key="psk-c-d")
    stream = await client.open_chat_stream({"model": "m", "messages": []}, api_key="psk-e-f")
    await stream.aclose()
    assert seen == ["Bearer psk-a-b", "Bearer psk-c-d", "Bearer psk-e-f"]
