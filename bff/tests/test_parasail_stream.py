import json

import httpx
import pytest

from app.parasail import ChatStream, Chunk, Done, Pricing, StreamError, Usage
from app.parasail.stream import parse_event


def test_done_marker_is_done():
    assert parse_event("[DONE]") == Done()


@pytest.mark.parametrize("payload,content,usage", [
    ('{"choices":[{"delta":{"content":"Hi"}}]}', "Hi", None),
    ('{"choices":[{"delta":{"role":"assistant","content":""}}]}', None, None),
    ('{"choices":[],"usage":{"prompt_tokens":5,"completion_tokens":3,"total_tokens":8}}', None, Usage(5, 3)),
    ('{"choices":[],"usage":{"prompt_tokens":"5","completion_tokens":-1}}', None, Usage()),
    ('{"choices":[],"usage":{"prompt_tokens":true}}', None, Usage()),
])
def test_parse_event_chunk(payload, content, usage):
    assert parse_event(payload) == Chunk(payload, content, usage)


@pytest.mark.parametrize("payload", ["not json", "[1,2]", '"str"'])
def test_parse_event_non_object_is_plain_chunk(payload):
    assert parse_event(payload) == Chunk(payload)


@pytest.mark.parametrize("error,expected_type", [
    ({"code": 503, "message": "x"}, "upstream_unavailable"),
    ({"code": 400, "message": "x"}, "invalid_request"),
    ({"message": "x"}, "upstream_unavailable"),
])
def test_parse_event_error_frame_is_normalized(error, expected_type):
    event = parse_event('{"error":' + json.dumps(error) + "}")
    assert isinstance(event, StreamError) and event.error.type == expected_type


def test_pricing_cost_is_per_million_tokens():
    assert Pricing(0.40, 0.80).cost_usd(10, 20) == pytest.approx(2e-5)


async def collect(stream: ChatStream) -> list:
    return [event async for event in stream.events()]


@pytest.mark.anyio
async def test_events_reassemble_frames_split_across_bytes():
    async def agen():
        yield b'data: {"choices":[{"delta":{"con'
        yield b'tent":"Hi"}}]}\n\ndata: [DO'
        yield b"NE]\n\n"

    events = await collect(ChatStream(httpx.Response(200, content=agen())))
    assert [type(e) for e in events] == [Chunk, Done]
    assert events[0].content == "Hi"


@pytest.mark.anyio
async def test_events_end_quietly_on_midstream_transport_error():
    async def agen():
        yield b'data: {"choices":[{"delta":{"content":"a"}}]}\n\n'
        raise httpx.ReadTimeout("slow")

    events = await collect(ChatStream(httpx.Response(200, content=agen())))
    assert [e.content for e in events] == ["a"]


@pytest.mark.anyio
async def test_aclose_closes_response():
    async def agen():
        yield b"data: [DONE]\n\n"

    response = httpx.Response(200, content=agen())
    await ChatStream(response).aclose()
    assert response.is_closed
