import json

import anyio
import httpx
import pytest

from app.chat.stream import RelayStream, StreamStats, relay_stream
from app.errors import ApiError, ErrorType
from app.http_utils.sse import SseParser
from app.parasail import ChatStream, Usage

USAGE = {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8}


def frame(payload) -> bytes:
    return b"data: " + (payload if isinstance(payload, str) else json.dumps(payload)).encode() + b"\n\n"


def content(text: str) -> dict:
    return {"choices": [{"index": 0, "delta": {"content": text}}]}


async def collect(gen) -> list[str]:
    parser = SseParser()
    out = []
    async for chunk in gen:
        out.extend(parser.feed(chunk))
    return out


def run(upstream, *, drop_after=None, drop_error=None, clock=None):
    stats = StreamStats(model_label="m", started_at=0.0)
    finished = []
    kwargs = {"clock": clock} if clock else {}
    gen = relay_stream(upstream, stats, request_id="rid12345", drop_after=drop_after, drop_error=drop_error,
                       on_finish=finished.append, **kwargs)
    return gen, stats, finished


@pytest.mark.anyio
async def test_read_timeout_midstream_emits_error_event():
    async def agen():
        yield frame(content("a"))
        raise httpx.ReadTimeout("slow")

    response = httpx.Response(200, content=agen())
    upstream = ChatStream(response)
    gen, stats, finished = run(upstream)
    got = await collect(gen)
    err = json.loads(got[-1])["error"]
    assert err["type"] == "upstream_dropped" and err["request_id"] == "rid12345"
    assert stats.outcome == "upstream_dropped" and stats.error_type == "upstream_dropped"
    assert stats.chunks == 1 and finished == [stats] and response.is_closed


@pytest.mark.anyio
async def test_client_abort_marks_client_aborted_and_closes_upstream():
    async def agen():
        for i in range(5):
            yield frame(content(str(i)))
        yield frame("[DONE]")

    response = httpx.Response(200, content=agen())
    upstream = ChatStream(response)
    gen, stats, finished = run(upstream)
    await gen.__anext__()
    await gen.aclose()
    assert stats.outcome == "client_aborted" and response.is_closed and finished == [stats]


@pytest.mark.anyio
async def test_drop_after_cuts_stream():
    async def agen():
        for i in range(5):
            yield frame(content(str(i)))
        yield frame("[DONE]")

    response = httpx.Response(200, content=agen())
    upstream = ChatStream(response)
    gen, stats, finished = run(upstream, drop_after=2)
    got = await collect(gen)
    assert [json.loads(p) for p in got[:2]] == [content("0"), content("1")]
    assert len(got) == 3 and json.loads(got[2])["error"]["type"] == "upstream_dropped"
    assert stats.injected is True and stats.outcome == "upstream_dropped"
    assert finished == [stats] and response.is_closed


@pytest.mark.anyio
async def test_drop_after_beyond_answer_length_still_drops_at_the_end():
    """N larger than the answer: relay every chunk, then the drop error instead of [DONE] (the fault always fires)."""

    async def agen():
        for i in range(3):
            yield frame(content(str(i)))
        yield frame("[DONE]")

    response = httpx.Response(200, content=agen())
    upstream = ChatStream(response)
    gen, stats, finished = run(upstream, drop_after=10)
    got = await collect(gen)
    assert [json.loads(p) for p in got[:3]] == [content("0"), content("1"), content("2")]
    assert len(got) == 4 and "[DONE]" not in got
    assert json.loads(got[3])["error"]["type"] == "upstream_dropped"
    assert stats.injected is True and stats.outcome == "upstream_dropped" and stats.chunks == 3
    assert finished == [stats] and response.is_closed


@pytest.mark.anyio
async def test_drop_after_with_drop_error_emits_that_error_after_n_chunks():
    async def agen():
        for i in range(5):
            yield frame(content(str(i)))
        yield frame("[DONE]")

    response = httpx.Response(200, content=agen())
    upstream = ChatStream(response)
    limited = ApiError(ErrorType.RATE_LIMITED, 429, "Rate limited by upstream.", True)
    gen, stats, finished = run(upstream, drop_after=2, drop_error=limited)
    got = await collect(gen)
    assert [json.loads(p) for p in got[:2]] == [content("0"), content("1")]
    assert len(got) == 3 and json.loads(got[2])["error"]["type"] == "rate_limited"
    assert stats.injected is True and stats.outcome == "upstream_error" and stats.error_type == "rate_limited"
    assert finished == [stats] and response.is_closed


@pytest.mark.anyio
async def test_ttft_and_usage_captured():
    now = [0.0]

    async def agen():
        now[0] = 1.0
        yield frame({"choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}}]})
        now[0] = 2.0
        yield frame(content("Hi"))
        now[0] = 3.0
        yield frame(content(" there"))
        yield frame({"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}], "usage": USAGE})
        yield frame("[DONE]")

    response = httpx.Response(200, content=agen())
    upstream = ChatStream(response)
    gen, stats, finished = run(upstream, clock=lambda: now[0])
    got = await collect(gen)
    assert got[-1] == "[DONE]" and len(got) == 5
    assert stats.first_token_at == 2.0 and stats.chunks == 2
    assert stats.usage == Usage(5, 3) and stats.outcome == "completed" and stats.error_type is None
    assert finished == [stats] and response.is_closed


class HangingStream(httpx.AsyncByteStream):
    """Yields one event then blocks; its close needs a checkpoint, like a pooled connection."""

    def __init__(self):
        self.released = False
        self.blocked = anyio.Event()

    async def __aiter__(self):
        yield frame(content("a"))
        self.blocked.set()
        await anyio.sleep_forever()

    async def aclose(self):
        await anyio.sleep(0)  # re-cancelled here unless the caller shields the close
        self.released = True


@pytest.mark.anyio
async def test_cancellation_midstream_is_client_aborted_and_close_is_shielded():
    stream = HangingStream()
    upstream = ChatStream(httpx.Response(200, stream=stream))
    gen, stats, finished = run(upstream)

    async def consume():
        async for _ in gen:
            pass

    async with anyio.create_task_group() as tg:
        tg.start_soon(consume)
        await stream.blocked.wait()
        tg.cancel_scope.cancel()

    assert stats.outcome == "client_aborted" and stats.chunks == 1
    assert stream.released and finished == [stats]


@pytest.mark.anyio
async def test_abort_while_sending_done_keeps_completed():
    async def agen():
        yield frame("[DONE]")

    response = httpx.Response(200, content=agen())
    upstream = ChatStream(response)
    gen, stats, finished = run(upstream)
    assert await gen.__anext__() == b"data: [DONE]\n\n"
    await gen.aclose()
    assert stats.outcome == "completed" and finished == [stats] and response.is_closed


@pytest.mark.anyio
async def test_drop_after_zero_sends_only_error_event():
    async def agen():
        yield frame(content("a"))
        yield frame("[DONE]")

    response = httpx.Response(200, content=agen())
    upstream = ChatStream(response)
    gen, stats, finished = run(upstream, drop_after=0)
    got = await collect(gen)
    assert len(got) == 1 and json.loads(got[0])["error"]["type"] == "upstream_dropped"
    assert stats.injected is True and stats.chunks == 0 and finished == [stats] and response.is_closed


@pytest.mark.anyio
async def test_multiline_data_payload_reframed_per_line():
    async def agen():
        yield b"data: line1\ndata: line2\n\n"
        yield frame("[DONE]")

    upstream = ChatStream(httpx.Response(200, content=agen()))
    gen, _, _ = run(upstream)
    chunks = [c async for c in gen]
    assert chunks[0] == b"data: line1\ndata: line2\n\n"


@pytest.mark.anyio
async def test_upstream_error_frame_is_normalized_and_stops():
    async def agen():
        yield frame(content("a"))
        yield frame({"error": {"object": "error", "message": "engine overloaded", "type": "ServiceUnavailable", "code": 503}})
        yield frame("[DONE]")

    response = httpx.Response(200, content=agen())
    upstream = ChatStream(response)
    gen, stats, finished = run(upstream)
    got = await collect(gen)
    assert len(got) == 2 and json.loads(got[0]) == content("a")
    err = json.loads(got[1])["error"]
    assert err["type"] == "upstream_unavailable" and err["code"] == 503
    assert err["request_id"] == "rid12345" and err["retryable"] is True
    assert set(err) == {"type", "code", "message", "request_id", "retryable"}
    assert stats.outcome == "upstream_error" and stats.error_type == "upstream_unavailable"
    assert finished == [stats] and response.is_closed


@pytest.mark.anyio
async def test_upstream_error_frame_with_client_error_code():
    async def agen():
        yield frame({"error": {"message": "context too long", "type": "BadRequestError", "code": 400}})

    upstream = ChatStream(httpx.Response(200, content=agen()))
    gen, stats, finished = run(upstream)
    got = await collect(gen)
    err = json.loads(got[0])["error"]
    assert len(got) == 1 and err["type"] == "invalid_request" and err["retryable"] is False
    assert "context too long" in err["message"]
    assert stats.outcome == "upstream_error" and stats.error_type == "invalid_request"


@pytest.mark.anyio
async def test_upstream_error_frame_without_code_is_upstream_unavailable():
    async def agen():
        yield frame({"error": {"message": "boom"}})

    upstream = ChatStream(httpx.Response(200, content=agen()))
    gen, stats, _ = run(upstream)
    got = await collect(gen)
    err = json.loads(got[0])["error"]
    assert err["type"] == "upstream_unavailable" and err["retryable"] is True
    assert stats.outcome == "upstream_error"


@pytest.mark.anyio
async def test_decoding_error_midstream_is_upstream_dropped():
    async def agen():
        yield frame(content("a"))
        raise httpx.DecodingError("bad gzip")

    response = httpx.Response(200, content=agen())
    upstream = ChatStream(response)
    gen, stats, finished = run(upstream)
    got = await collect(gen)
    assert json.loads(got[-1])["error"]["type"] == "upstream_dropped"
    assert stats.outcome == "upstream_dropped" and finished == [stats] and response.is_closed


def relay(upstream, *, drop_after=None):
    stats = StreamStats(model_label="m", started_at=0.0)
    finished = []
    stream = RelayStream(upstream, stats, request_id="rid12345", drop_after=drop_after, on_finish=finished.append)
    return stream, stats, finished


def five_then_done() -> httpx.Response:
    async def agen():
        for i in range(5):
            yield frame(content(str(i)))
        yield frame("[DONE]")

    return httpx.Response(200, content=agen())


@pytest.mark.anyio
async def test_relay_never_iterated_aclose_closes_upstream_and_finishes_once():
    response = five_then_done()
    stream, stats, finished = relay(ChatStream(response))
    await stream.aclose()
    assert response.is_closed and stats.outcome == "client_aborted" and finished == [stats]
    await stream.aclose()
    assert finished == [stats]


@pytest.mark.anyio
async def test_relay_never_iterated_close_is_shielded_and_still_finishes():
    hanging = HangingStream()
    stream, stats, finished = relay(ChatStream(httpx.Response(200, stream=hanging)))
    with anyio.CancelScope() as scope:
        scope.cancel()
        await stream.aclose()
    assert hanging.released and stats.outcome == "client_aborted" and finished == [stats]


@pytest.mark.anyio
async def test_relay_iterated_to_done_then_aclose_finishes_once():
    response = five_then_done()
    stream, stats, finished = relay(ChatStream(response))
    got = await collect(stream)
    assert got[-1] == "[DONE]"
    await stream.aclose()
    await stream.aclose()
    assert stats.outcome == "completed" and finished == [stats] and response.is_closed


@pytest.mark.anyio
async def test_relay_one_frame_then_aclose_is_client_aborted():
    response = five_then_done()
    stream, stats, finished = relay(ChatStream(response))
    await stream.__anext__()
    await stream.aclose()
    await stream.aclose()
    assert stats.outcome == "client_aborted" and finished == [stats] and response.is_closed


@pytest.mark.anyio
async def test_relay_cancelled_inside_anext_then_aclose_finishes_once():
    hanging = HangingStream()
    stream, stats, finished = relay(ChatStream(httpx.Response(200, stream=hanging)))

    async def consume():
        async for _ in stream:
            pass

    async with anyio.create_task_group() as tg:
        tg.start_soon(consume)
        await hanging.blocked.wait()
        tg.cancel_scope.cancel()
    await stream.aclose()
    assert stats.outcome == "client_aborted" and hanging.released and finished == [stats]


@pytest.mark.anyio
async def test_relay_never_iterated_failed_close_then_iteration_yields_nothing():
    class FailingClose:
        async def aclose(self):
            raise RuntimeError("upstream close failed")

    stream, stats, finished = relay(FailingClose())
    with pytest.raises(RuntimeError):
        await stream.aclose()
    assert [chunk async for chunk in stream] == []
    assert finished == [stats]
