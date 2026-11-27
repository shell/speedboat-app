from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from ..faults import parse_faults
from ..http_utils.constants import SSE_HEADERS, SSE_MEDIA_TYPE
from ..obs.request_id import request_id_var

router = APIRouter()


class ChatMessage(BaseModel):
    model_config = ConfigDict(extra="ignore")

    role: Literal["system", "user", "assistant"]
    content: str


class ChatRequest(BaseModel):
    """Allowlist of fields forwarded to Parasail; anything else is dropped."""

    model_config = ConfigDict(extra="ignore")

    model: str = Field(min_length=1, max_length=200)
    messages: list[ChatMessage] = Field(min_length=1, max_length=200)
    temperature: float | None = Field(default=None, ge=0, le=2)
    top_p: float | None = Field(default=None, gt=0, le=1)
    max_tokens: int | None = Field(default=None, ge=1, le=32768)
    stop: list[str] | None = Field(default=None, max_length=4)
    seed: int | None = None


@router.post("/api/chat/completions")
async def chat_completions(body: ChatRequest, request: Request):
    faults = parse_faults(request.headers, request.app.state.settings.faults_enabled)
    # Started before the StreamingResponse so pre-stream errors become a JSON
    # envelope with the mapped status rather than a 200 SSE stream.
    stream = await request.app.state.chat.start(
        body.model_dump(exclude_none=True), faults=faults, request_id=request_id_var.get()
    )
    return StreamingResponse(stream, media_type=SSE_MEDIA_TYPE, headers=SSE_HEADERS)
