import json

import httpx
import pytest
from prometheus_client import CollectorRegistry
from starlette.requests import ClientDisconnect

from app.main import create_app
from app.routes.deps import get_identity, get_org_key
from conftest import ACME_KEY, ALICE, BASE_SETTINGS, MODEL_70B

SSE_BODY = (
    'data: {"choices":[{"index":0,"delta":{"content":"hello"}}]}\n\n'
    'data: {"choices":[],"usage":{"prompt_tokens":5,"completion_tokens":3}}\n\n'
    "data: [DONE]\n\n"
).encode()


def handler(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/v1/models":
        return httpx.Response(200, json={"object": "list", "data": [MODEL_70B]})
    return httpx.Response(200, content=SSE_BODY, headers={"content-type": "text/event-stream"})


@pytest.mark.anyio
async def test_client_gone_before_first_frame_releases_stream_via_real_route(caplog):
    # Guards routes/chat.py returning ClosingStreamingResponse: with a plain StreamingResponse the
    # relay is never advanced, so neither the gauge nor the upstream connection is released.
    registry = CollectorRegistry()
    app = create_app(BASE_SETTINGS, registry=registry, transport=httpx.MockTransport(handler))
    app.dependency_overrides[get_identity] = lambda: ALICE
    app.dependency_overrides[get_org_key] = lambda: ACME_KEY
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.4"},
        "http_version": "1.1",
        "method": "POST",
        "path": "/api/chat/completions",
        "raw_path": b"/api/chat/completions",
        "query_string": b"",
        "headers": [(b"content-type", b"application/json"), (b"host", b"test")],
        "client": ("test", 1),
        "server": ("test", 80),
        "scheme": "http",
        "root_path": "",
    }
    body = json.dumps({"model": MODEL_70B["id"], "messages": [{"role": "user", "content": "hi"}]}).encode()
    sent_body = False

    async def receive():
        nonlocal sent_body
        if not sent_body:
            sent_body = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}

    async def send(message):
        if message["type"] == "http.response.start":
            raise OSError("client gone")

    async with app.router.lifespan_context(app):
        with caplog.at_level("INFO", logger="bff"):
            with pytest.raises((ClientDisconnect, OSError)):
                await app(scope, receive, send)
    assert registry.get_sample_value("llm_active_streams") == 0
    ends = [r for r in caplog.records if r.getMessage() == "chat.stream_end"]
    assert len(ends) == 1 and ends[0].fields["outcome"] == "client_aborted"
