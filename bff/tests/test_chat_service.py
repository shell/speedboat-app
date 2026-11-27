import anyio
import httpx
import pytest
from prometheus_client import CollectorRegistry
from starlette.requests import ClientDisconnect

import app.chat.service as service_mod
from app.chat.service import ChatService
from app.errors import ApiError
from app.faults import Faults
from app.http_utils.constants import SSE_MEDIA_TYPE
from app.obs.metrics import Metrics
from app.parasail import Catalogs, ParasailClient
from app.routes.streaming import ClosingStreamingResponse
from conftest import ACME_KEY, ALICE, MODEL_70B

MODEL = MODEL_70B["id"]
PAYLOAD = {"model": MODEL, "messages": [{"role": "user", "content": "hi"}]}
NO_FAULTS = Faults(simulate=None, drop_after=None)
SSE_BODY = (
    'data: {"choices":[{"index":0,"delta":{"content":"hello"}}]}\n\n'
    'data: {"choices":[],"usage":{"prompt_tokens":5,"completion_tokens":3}}\n\n'
    "data: [DONE]\n\n"
).encode()


class FakeClock:
    def __init__(self, start: float = 100.0):
        self.now = start

    def __call__(self) -> float:
        return self.now


def make_service(chat_response: httpx.Response, clock=None):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"object": "list", "data": [MODEL_70B]})
        return chat_response

    registry = CollectorRegistry()
    metrics = Metrics(registry)
    http_client = httpx.AsyncClient(base_url="http://upstream.test", transport=httpx.MockTransport(handler))
    parasail = ParasailClient(http_client)
    kwargs = {"clock": clock} if clock is not None else {}
    service = ChatService(parasail=parasail, catalogs=Catalogs(parasail), metrics=metrics, **kwargs)
    return service, registry, http_client, metrics


def ok_response() -> httpx.Response:
    return httpx.Response(200, content=SSE_BODY, headers={"content-type": "text/event-stream"})


@pytest.mark.anyio
async def test_gauge_is_one_while_open_and_zero_after_consumed():
    service, reg, http, _ = make_service(ok_response())
    async with http:
        stream = await service.start(PAYLOAD, key=ACME_KEY, identity=ALICE, faults=NO_FAULTS, request_id="r1")
        assert reg.get_sample_value("llm_active_streams") == 1
        frames = [f async for f in stream]
    assert frames[-1].strip() == b"data: [DONE]"
    assert reg.get_sample_value("llm_active_streams") == 0


@pytest.mark.anyio
async def test_gauge_stays_zero_when_upstream_open_fails():
    service, reg, http, _ = make_service(httpx.Response(500, json={"error": "boom"}))
    async with http:
        with pytest.raises(ApiError):
            await service.start(PAYLOAD, key=ACME_KEY, identity=ALICE, faults=NO_FAULTS, request_id="r1")
    assert (reg.get_sample_value("llm_active_streams") or 0) == 0


@pytest.mark.anyio
async def test_gauge_returns_to_zero_and_failure_logged_when_finish_stream_raises(monkeypatch, caplog):
    def boom(*a, **k):
        raise RuntimeError("bug")

    monkeypatch.setattr(service_mod, "finish_stream", boom)
    service, reg, http, _ = make_service(ok_response())
    async with http:
        with caplog.at_level("ERROR", logger="bff"):
            stream = await service.start(PAYLOAD, key=ACME_KEY, identity=ALICE, faults=NO_FAULTS, request_id="r1")
            frames = [f async for f in stream]
    assert frames[-1].strip() == b"data: [DONE]"
    assert reg.get_sample_value("llm_active_streams") == 0
    assert any(r.getMessage() == "chat.telemetry_failed" for r in caplog.records)


@pytest.mark.anyio
async def test_stream_end_timings_come_from_the_injected_clock(caplog):
    clock = FakeClock(100.0)
    service, _, http, _ = make_service(ok_response(), clock=clock)
    async with http:
        with caplog.at_level("INFO", logger="bff"):
            stream = await service.start(PAYLOAD, key=ACME_KEY, identity=ALICE, faults=NO_FAULTS, request_id="r1")
            clock.now = 100.25
            it = stream.__aiter__()
            await it.__anext__()  # first content frame -> first token
            clock.now = 101.0
            async for _ in it:
                pass
    record = next(r for r in caplog.records if r.getMessage() == "chat.stream_end")
    fields = record.fields
    assert fields["ttft_ms"] == 250
    assert fields["duration_ms"] == 1000


@pytest.mark.anyio
async def test_gauge_returns_to_zero_when_a_metric_op_raises(monkeypatch):
    class Boom:
        def labels(self, *a, **k):
            raise RuntimeError("metric bug")

    service, reg, http, metrics = make_service(ok_response())
    monkeypatch.setattr(metrics, "llm_stream_outcomes", Boom())
    async with http:
        stream = await service.start(PAYLOAD, key=ACME_KEY, identity=ALICE, faults=NO_FAULTS, request_id="r1")
        frames = [f async for f in stream]
    assert frames[-1].strip() == b"data: [DONE]"
    assert reg.get_sample_value("llm_active_streams") == 0


@pytest.mark.anyio
async def test_client_abort_returns_gauge_to_zero_and_logs_client_aborted(caplog):
    service, reg, http, _ = make_service(ok_response())
    async with http:
        with caplog.at_level("INFO", logger="bff"):
            stream = await service.start(PAYLOAD, key=ACME_KEY, identity=ALICE, faults=NO_FAULTS, request_id="r1")
            assert reg.get_sample_value("llm_active_streams") == 1
            it = stream.__aiter__()
            await it.__anext__()  # consume the first frame, then the client goes away
            await it.aclose()
    assert reg.get_sample_value("llm_active_streams") == 0
    record = next(r for r in caplog.records if r.getMessage() == "chat.stream_end")
    assert record.fields["outcome"] == "client_aborted"


@pytest.mark.anyio
async def test_stream_that_never_starts_releases_gauge_and_logs_client_aborted(caplog):
    # ASGI >= 2.4: a failing send() surfaces as OSError on http.response.start, before the body
    # iterator is ever advanced. Cleanup must still close upstream and release the gauge.
    service, reg, http, _ = make_service(ok_response())
    scope = {"type": "http", "asgi": {"spec_version": "2.4"}, "method": "POST", "path": "/"}

    async def receive():
        return {"type": "http.disconnect"}

    async def send(message):
        if message["type"] == "http.response.start":
            raise OSError("client gone")

    async with http:
        with caplog.at_level("INFO", logger="bff"):
            stream = await service.start(PAYLOAD, key=ACME_KEY, identity=ALICE, faults=NO_FAULTS, request_id="r1")
            assert reg.get_sample_value("llm_active_streams") == 1
            response = ClosingStreamingResponse(stream, media_type=SSE_MEDIA_TYPE)
            with pytest.raises((ClientDisconnect, OSError)):
                await response(scope, receive, send)
    assert reg.get_sample_value("llm_active_streams") == 0
    ends = [r for r in caplog.records if r.getMessage() == "chat.stream_end"]
    assert len(ends) == 1 and ends[0].fields["outcome"] == "client_aborted"


@pytest.mark.anyio
async def test_disconnect_before_first_frame_on_older_asgi_releases_gauge(caplog):
    # ASGI < 2.4: Starlette races the body against receive(); the disconnect cancels the body task
    # while it is still stuck sending http.response.start, so the stream is never advanced.
    service, reg, http, _ = make_service(ok_response())
    scope = {"type": "http", "asgi": {"spec_version": "2.3"}, "method": "POST", "path": "/"}

    async def receive():
        return {"type": "http.disconnect"}

    async def send(message):
        if message["type"] == "http.response.start":
            await anyio.sleep_forever()

    async with http:
        with caplog.at_level("INFO", logger="bff"):
            stream = await service.start(PAYLOAD, key=ACME_KEY, identity=ALICE, faults=NO_FAULTS, request_id="r1")
            await ClosingStreamingResponse(stream, media_type=SSE_MEDIA_TYPE)(scope, receive, send)
    assert reg.get_sample_value("llm_active_streams") == 0
    ends = [r for r in caplog.records if r.getMessage() == "chat.stream_end"]
    assert len(ends) == 1 and ends[0].fields["outcome"] == "client_aborted"
