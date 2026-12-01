import json

import httpx
import pytest

from app.faults import Faults, parse_faults
from conftest import MODEL_70B

MODEL = MODEL_70B["id"]
CHAT = {"model": MODEL, "messages": [{"role": "user", "content": "hi"}]}


def test_faults_ignored_when_disabled():
    h = {"X-Debug-Simulate": "503", "X-Debug-Drop-After": "1"}
    assert parse_faults(h, enabled=False) == Faults(None, None)


@pytest.mark.parametrize("raw,expected", [("503", 503), ("400", 400), ("599", 599), ("200", None), ("600", None), ("abc", None)])
def test_simulate_parsing(raw, expected):
    assert parse_faults({"X-Debug-Simulate": raw}, enabled=True).simulate == expected


@pytest.mark.parametrize("raw,expected", [("0", 0), ("3", 3), ("-1", None), ("x", None)])
def test_drop_after_parsing(raw, expected):
    assert parse_faults({"X-Debug-Drop-After": raw}, enabled=True).drop_after == expected


def _chunk(text):
    return "data: " + json.dumps({"choices": [{"index": 0, "delta": {"content": text}}]}) + "\n\n"


def test_simulate_forwarded_as_query(make_client):
    seen = []

    def handler(request):
        seen.append(request)
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"object": "list", "data": [MODEL_70B]})
        return httpx.Response(503, json={"error": {"message": "x"}})

    client, _ = make_client(handler, faults_enabled=True)
    r = client.post("/api/chat/completions", json=CHAT, headers={"X-Debug-Simulate": "503"})
    assert r.status_code == 503
    assert [q.url.params.get("_simulate") for q in seen if q.url.path == "/v1/chat/completions"] == ["503"]
    r = client.get("/api/models", headers={"X-Debug-Simulate": "502"})
    assert [q.url.params.get("_simulate") for q in seen if q.url.path == "/v1/models"][-1] == "502"


def test_simulate_not_forwarded_when_disabled(make_client):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"object": "list", "data": [MODEL_70B]})

    client, _ = make_client(handler)
    client.get("/api/models", headers={"X-Debug-Simulate": "503"})
    assert all("_simulate" not in q.url.params for q in seen)


def test_drop_after_route_level(make_client, caplog):
    body = (_chunk("a") + _chunk("b") + _chunk("c") + "data: [DONE]\n\n").encode()

    def handler(request):
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"object": "list", "data": [MODEL_70B]})
        return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})

    client, _ = make_client(handler, faults_enabled=True)
    with caplog.at_level("INFO", logger="bff"):
        r = client.post("/api/chat/completions", json=CHAT, headers={"X-Debug-Drop-After": "1"})
    text = r.text
    assert text.count('"content"') == 1 and "upstream_dropped" in text and "[DONE]" not in text
    end = [x for x in caplog.records if x.getMessage() == "chat.stream_end"]
    assert len(end) == 1 and end[0].fields["injected"] is True


def test_simulate_with_drop_after_streams_n_chunks_then_the_simulated_error(make_client, caplog):
    """Both faults: the upstream is not asked to fail up front; N chunks stream, then the simulated error."""
    body = (_chunk("a") + _chunk("b") + _chunk("c") + "data: [DONE]\n\n").encode()
    seen = []

    def handler(request):
        seen.append(request)
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"object": "list", "data": [MODEL_70B]})
        return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})

    client, _ = make_client(handler, faults_enabled=True)
    with caplog.at_level("INFO", logger="bff"):
        r = client.post(
            "/api/chat/completions", json=CHAT, headers={"X-Debug-Simulate": "429", "X-Debug-Drop-After": "2"}
        )
    assert r.status_code == 200
    assert all("_simulate" not in q.url.params for q in seen if q.url.path == "/v1/chat/completions")
    events = [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")]
    assert [e["choices"][0]["delta"]["content"] for e in events[:-1]] == ["a", "b"]
    assert events[-1]["error"]["type"] == "rate_limited" and "[DONE]" not in r.text
    end = [x for x in caplog.records if x.getMessage() == "chat.stream_end"]
    assert len(end) == 1
    assert end[0].fields["outcome"] == "upstream_error" and end[0].fields["error_type"] == "rate_limited"
    assert end[0].fields["injected"] is True
