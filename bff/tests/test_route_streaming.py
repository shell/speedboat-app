import pytest
from starlette.requests import ClientDisconnect

from app.routes.streaming import ClosingStreamingResponse

SCOPE = {"type": "http", "asgi": {"spec_version": "2.4"}, "method": "GET", "path": "/"}


async def receive():
    return {"type": "http.disconnect"}


def body(events: list[str]):
    async def gen():
        try:
            yield b"a"
            yield b"b"
        finally:
            events.append("cleanup")

    return gen()


@pytest.mark.anyio
async def test_full_response_then_aclose_cleans_up_once():
    events: list[str] = []
    sent = []

    async def send(message):
        sent.append(message)

    await ClosingStreamingResponse(body(events))(SCOPE, receive, send)
    assert [m.get("body") for m in sent[1:]] == [b"a", b"b", b""]
    assert events == ["cleanup"]


@pytest.mark.anyio
async def test_send_failure_mid_body_closes_the_iterator_deterministically():
    # Abandoned at a yield: cleanup must run now, not whenever the async-gen finalizer fires.
    events: list[str] = []

    async def send(message):
        if message["type"] == "http.response.body":
            raise OSError("client gone")

    with pytest.raises((ClientDisconnect, OSError)):
        await ClosingStreamingResponse(body(events))(SCOPE, receive, send)
    assert events == ["cleanup"]


@pytest.mark.anyio
async def test_body_without_aclose_is_left_alone():
    sent = []

    async def send(message):
        sent.append(message)

    class Plain:
        def __init__(self):
            self.items = iter([b"x"])

        def __aiter__(self):
            return self

        async def __anext__(self):
            try:
                return next(self.items)
            except StopIteration:
                raise StopAsyncIteration from None

    await ClosingStreamingResponse(Plain())(SCOPE, receive, send)
    assert [m.get("body") for m in sent[1:]] == [b"x", b""]
