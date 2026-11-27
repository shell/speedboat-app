import logging
import time
from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from ..chat_stream import StreamStats, relay_stream
from ..faults import parse_faults
from ..http_utils.constants import SSE_HEADERS, SSE_MEDIA_TYPE
from ..obs.logging import log_event
from ..obs.stream_telemetry import finish_stream
from ..request_id import request_id_var

router = APIRouter()


class ChatMessage(BaseModel):
    model_config = ConfigDict(extra="ignore")

    role: Literal["system", "user", "assistant"]
    content: str


class ChatRequest(BaseModel):
    """Allowlist of fields forwarded upstream; anything else is dropped."""

    model_config = ConfigDict(extra="ignore")

    model: str = Field(min_length=1, max_length=200)
    messages: list[ChatMessage] = Field(min_length=1, max_length=200)
    temperature: float | None = Field(default=None, ge=0, le=2)
    top_p: float | None = Field(default=None, gt=0, le=1)
    max_tokens: int | None = Field(default=None, ge=1, le=32768)
    stop: list[str] | None = Field(default=None, max_length=4)
    seed: int | None = None


def upstream_body(req: ChatRequest) -> dict:
    return {**req.model_dump(exclude_none=True), "stream": True, "stream_options": {"include_usage": True}}


@router.post("/api/chat/completions")
async def chat_completions(body: ChatRequest, request: Request):
    state = request.app.state
    started_at = time.monotonic()
    faults = parse_faults(request.headers, state.settings.faults_enabled)
    request_id = request_id_var.get()
    await state.catalog.ensure_loaded()
    # Built before opening upstream so a failure here cannot leak the response.
    stats = StreamStats(model_label=state.catalog.label_for(body.model), started_at=started_at)
    pricing = state.catalog.pricing_for(body.model)
    # Opened before the StreamingResponse so pre-stream upstream errors become
    # a JSON envelope with the mapped status rather than a 200 SSE stream.
    upstream = await state.upstream.open_chat_stream(upstream_body(body), simulate=faults.simulate)
    state.metrics.llm_active_streams.inc()

    def on_finish(s: StreamStats) -> None:
        # May run outside the request context (async-generator finalizer) and
        # must never raise: telemetry cannot break stream teardown.
        try:
            finish_stream(s, metrics=state.metrics, pricing=pricing, now=time.monotonic(), request_id=request_id)
        except Exception as e:
            log_event("chat.telemetry_failed", logging.ERROR, request_id=request_id, error_type=type(e).__name__)

    return StreamingResponse(
        relay_stream(
            upstream,
            stats,
            request_id=request_id,
            drop_after=faults.drop_after,
            on_finish=on_finish,
        ),
        media_type=SSE_MEDIA_TYPE,
        headers=SSE_HEADERS,
    )
