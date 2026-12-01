import json

import httpx
import pytest

from app.http_utils.sse import SseParser
from conftest import MODEL_70B

MODEL = MODEL_70B["id"]
CHAT = {"model": MODEL, "messages": [{"role": "user", "content": "hi"}]}
USAGE = {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8}


def content(text: str) -> dict:
    return {"object": "chat.completion.chunk", "choices": [{"index": 0, "delta": {"content": text}}]}


def usage_chunk() -> dict:
    return {"object": "chat.completion.chunk",
            "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}], "usage": USAGE}


def sse_body(*payloads) -> bytes:
    return b"".join(
        b"data: " + (p if isinstance(p, str) else json.dumps(p)).encode() + b"\n\n" for p in payloads
    )


def upstream(chat_response: httpx.Response, seen: list | None = None):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"object": "list", "data": [MODEL_70B]})
        if seen is not None:
            seen.append(request)
        return chat_response

    return handler


def payloads(r) -> list[str]:
    return SseParser().feed(r.content)


def test_streams_events_and_done(make_client):
    events = [content("Hel"), content("lo"), content("!"), usage_chunk(), "[DONE]"]
    client, _ = make_client(upstream(httpx.Response(200, content=sse_body(*events))))
    r = client.post("/api/chat/completions", json=CHAT)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    assert r.headers["cache-control"] == "no-cache" and r.headers["x-accel-buffering"] == "no"
    got = payloads(r)
    assert [json.loads(p) for p in got[:-1]] == events[:-1]
    assert got[-1] == "[DONE]"


def test_upstream_body_allowlisted(make_client):
    seen = []
    client, _ = make_client(upstream(httpx.Response(200, content=sse_body("[DONE]")), seen))
    body = {**CHAT, "temperature": 0.5, "api_key": "x", "n": 5, "stream": False}
    client.post("/api/chat/completions", json=body)
    sent = json.loads(seen[0].content)
    assert "api_key" not in sent and "n" not in sent
    assert sent["stream"] is True and sent["stream_options"] == {"include_usage": True}
    assert sent["model"] == MODEL and sent["temperature"] == 0.5 and "top_p" not in sent
    assert seen[0].url.path == "/v1/chat/completions"
    assert seen[0].headers["authorization"] == "Bearer psk-test-secret"


def test_chat_uses_org_key(make_client):
    seen = []
    client, _ = make_client(upstream(httpx.Response(200, content=sse_body("[DONE]")), seen))
    client.post("/api/chat/completions", json=CHAT, headers={"Authorization": "Bearer psk-evil"})
    assert seen[0].headers["authorization"] == "Bearer psk-test-secret"


def test_chat_requires_identity(make_client):
    client, _ = make_client(upstream(httpx.Response(200, content=sse_body("[DONE]"))), identity=None)
    assert client.post("/api/chat/completions", json=CHAT).status_code == 401


@pytest.mark.db  # the real get_org_key queries Postgres
def test_chat_without_org_key_is_409(make_client, migrated_db, app_dsn):
    client, _ = make_client(
        upstream(httpx.Response(200, content=sse_body("[DONE]"))), key=None, database_url=app_dsn
    )
    assert client.post("/api/chat/completions", json=CHAT).status_code == 409


def test_invalid_body_is_400_envelope(make_client):
    client, _ = make_client(upstream(httpx.Response(200, content=sse_body("[DONE]"))))
    r = client.post("/api/chat/completions", json={**CHAT, "messages": []})
    assert r.status_code == 400 and r.json()["error"]["type"] == "invalid_request"


def test_pre_stream_404_is_json(make_client):
    err = {"detail": {"error": {"type": "model_not_found", "message": "Model 'nope' not found."}}}
    client, registry = make_client(upstream(httpx.Response(404, json=err)))
    r = client.post("/api/chat/completions", json={**CHAT, "model": "nope"})
    assert r.status_code == 404
    assert r.headers["content-type"].startswith("application/json")
    assert r.json()["error"]["type"] == "model_not_found"
    assert r.json()["error"]["request_id"] == r.headers["X-Request-ID"]
    assert registry.get_sample_value("upstream_requests_total", {"endpoint": "chat", "status": "404"}) == 1
    # The app wires the response-time histogram too: an error response is still a response.
    assert registry.get_sample_value("upstream_request_duration_seconds_count", {"endpoint": "chat"}) == 1


def test_missing_done_emits_error_event(make_client):
    body = sse_body(content("a"), content("b"))
    client, _ = make_client(upstream(httpx.Response(200, content=body)))
    r = client.post("/api/chat/completions", json=CHAT)
    got = payloads(r)
    assert "[DONE]" not in got
    err = json.loads(got[-1])["error"]
    assert err["type"] == "upstream_dropped" and err["retryable"] is True
    assert err["request_id"] == r.headers["X-Request-ID"]


def test_validation_message_names_the_field(make_client):
    client, _ = make_client(upstream(httpx.Response(200, content=sse_body("[DONE]"))))
    r = client.post("/api/chat/completions", json={**CHAT, "top_p": 0})
    assert r.status_code == 400
    assert r.json()["error"]["message"].startswith("top_p: ")
    r = client.post("/api/chat/completions", json={**CHAT, "messages": [{"role": "bot", "content": "x"}]})
    assert r.json()["error"]["message"].startswith("messages.0.role: ")
