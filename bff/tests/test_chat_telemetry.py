import json
import logging

import httpx
import pytest
from prometheus_client import CollectorRegistry

from app.chat.stream import StreamStats
from app.parasail import Pricing, Usage
from app.obs.logging import JsonFormatter
from app.obs.metrics import Metrics
from app.chat.telemetry import finish_stream, model_label
from app.obs.logging import LOGGER_NAME
from app.obs.request_id import request_id_var
from conftest import ACME_KEY, ALICE, MODEL_70B

MODEL = MODEL_70B["id"]
CHAT = {"model": MODEL, "messages": [{"role": "user", "content": "SECRET-PROMPT-123"}]}


@pytest.fixture
def reg():
    return CollectorRegistry()


@pytest.fixture
def m(reg):
    return Metrics(reg)


def stats(**kw):
    base = dict(started_at=10.0, first_token_at=10.2, chunks=7,
                usage=Usage(10, 20), outcome="completed")
    return StreamStats(MODEL, **{**base, **kw})


def test_stream_end_summary(m):
    out = finish_stream(stats(), metrics=m, pricing=Pricing(0.40, 0.80), now=11.0)
    assert out["ttft_ms"] == 200 and out["duration_ms"] == 1000 and out["cost_usd"] == pytest.approx(2e-5)
    assert out["prompt_tokens"] == 10 and out["completion_tokens"] == 20 and out["injected"] is False
    assert out["model"] == MODEL and out["outcome"] == "completed" and out["chunks"] == 7
    assert out["error_type"] is None


def test_completed_stream_metrics(m, reg):
    finish_stream(stats(), metrics=m, pricing=Pricing(0.40, 0.80), now=11.0)
    g = reg.get_sample_value
    assert g("llm_stream_outcomes_total", {"model": MODEL, "outcome": "completed"}) == 1
    assert g("llm_ttft_seconds_count", {"model": MODEL}) == 1
    assert g("llm_stream_duration_seconds_count", {"model": MODEL}) == 1
    assert g("llm_tokens_total", {"model": MODEL, "kind": "prompt"}) == 10
    assert g("llm_tokens_total", {"model": MODEL, "kind": "completion"}) == 20
    assert g("llm_cost_usd_total", {"model": MODEL}) == pytest.approx(2e-5)


def test_aborted_without_token(m, reg):
    s = stats(first_token_at=None, usage=None, outcome="client_aborted")
    out = finish_stream(s, metrics=m, pricing=Pricing(0.4, 0.8), now=11.0)
    g = reg.get_sample_value
    assert out["ttft_ms"] is None and out["cost_usd"] is None and out["prompt_tokens"] is None
    assert (g("llm_ttft_seconds_count", {"model": MODEL}) or 0) == 0
    assert g("llm_stream_outcomes_total", {"model": MODEL, "outcome": "client_aborted"}) == 1
    assert g("llm_tokens_total", {"model": MODEL, "kind": "prompt"}) is None


def test_usage_without_pricing_has_no_cost(m):
    out = finish_stream(stats(), metrics=m, pricing=None, now=11.0)
    assert out["cost_usd"] is None and out["prompt_tokens"] == 10


def test_stream_end_carries_request_id_outside_context(m):
    assert request_id_var.get() is None
    records: list[logging.LogRecord] = []

    class H(logging.Handler):
        def emit(self, record):
            records.append(record)

    lg = logging.getLogger(LOGGER_NAME)
    h = H()
    lg.addHandler(h)
    old = lg.level
    lg.setLevel(logging.INFO)
    try:
        finish_stream(stats(), metrics=m, pricing=None, now=11.0, request_id="rid-outside-ctx-1")
    finally:
        lg.removeHandler(h)
        lg.setLevel(old)
    line = json.loads(JsonFormatter().format(next(r for r in records if r.getMessage() == "chat.stream_end")))
    assert line["request_id"] == "rid-outside-ctx-1"


def _client(make_client, **kw):
    body = (
        'data: {"choices":[{"index":0,"delta":{"content":"hello"}}]}\n\n'
        'data: {"choices":[],"usage":{"prompt_tokens":5,"completion_tokens":3}}\n\n'
        "data: [DONE]\n\n"
    ).encode()

    def handler(request):
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"object": "list", "data": [MODEL_70B]})
        return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})

    return make_client(handler, **kw)


def test_active_streams_returns_to_zero(make_client):
    client, reg = _client(make_client)
    r = client.post("/api/chat/completions", json=CHAT)
    assert r.status_code == 200
    assert reg.get_sample_value("llm_active_streams") == 0
    assert reg.get_sample_value("llm_stream_outcomes_total", {"model": MODEL, "outcome": "completed"}) == 1


def test_no_prompt_text_or_key_in_logs(make_client, caplog):
    client, _ = _client(make_client)
    with caplog.at_level("DEBUG"):
        client.post("/api/chat/completions", json=CHAT)
    fmt = JsonFormatter()
    lines = [fmt.format(r) for r in caplog.records]
    assert any('"chat.stream_end"' in l for l in lines)
    assert not any("SECRET-PROMPT-123" in l or "psk-test-secret" in l for l in lines)


def test_telemetry_failure_does_not_break_stream(make_client, caplog, monkeypatch):
    import app.chat.service as chat_mod

    def boom(*a, **k):
        raise RuntimeError("bug")

    monkeypatch.setattr(chat_mod, "finish_stream", boom)
    client, _ = _client(make_client)
    with caplog.at_level("ERROR", logger="bff"):
        r = client.post("/api/chat/completions", json=CHAT)
    assert r.status_code == 200 and "[DONE]" in r.text
    assert any(x.getMessage() == "chat.telemetry_failed" for x in caplog.records)



def test_model_label_is_the_id_when_known_else_other():
    assert model_label(MODEL, known=True) == MODEL
    assert model_label("never-listed", known=False) == "other"


def test_stream_end_logs_org_user_key(make_client, caplog):
    client, _ = _client(make_client)
    with caplog.at_level("DEBUG"):
        client.post("/api/chat/completions", json=CHAT)
    end = next(r for r in caplog.records if r.getMessage() == "chat.stream_end")
    assert end.fields["org_id"] == str(ALICE.org_id)
    assert end.fields["user_id"] == str(ALICE.user_id)
    assert end.fields["key_id"] == str(ACME_KEY.key_id)
    fmt = JsonFormatter()
    assert not any("psk-test-secret" in fmt.format(r) for r in caplog.records)
