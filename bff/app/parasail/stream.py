"""Upstream chat stream: SSE wire format in, typed events out."""

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass

import httpx

from ..errors import ApiError
from ..http_utils.sse import SseParser
from .constants import STREAM_DONE
from .errors import normalize_stream_error


@dataclass(frozen=True)
class Usage:
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


@dataclass(frozen=True)
class Chunk:
    payload: str  # raw SSE data payload, relayed to the browser verbatim
    content: str | None = None  # non-empty delta text, if any
    usage: Usage | None = None  # token usage (final chunk with include_usage)


@dataclass(frozen=True)
class Done:
    """Upstream sent the [DONE] terminator."""


@dataclass(frozen=True)
class StreamError:
    error: ApiError  # in-stream {"error": {...}} frame, already normalized


StreamEvent = Chunk | Done | StreamError


def _count(value) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _parse_usage(usage: dict) -> Usage:
    """Token counts from a chunk's `usage` object; missing or malformed counts are None."""
    return Usage(_count(usage.get("prompt_tokens")), _count(usage.get("completion_tokens")))


def parse_event(payload: str) -> StreamEvent:
    """Classify one SSE data payload. Non-JSON-object payloads are plain chunks (relayed as-is, not counted)."""
    if payload == STREAM_DONE:
        return Done()
    try:
        obj = json.loads(payload)
    except ValueError:
        return Chunk(payload)
    if not isinstance(obj, dict):
        return Chunk(payload)
    if isinstance(obj.get("error"), dict):
        return StreamError(normalize_stream_error(obj["error"]))
    usage = _parse_usage(obj["usage"]) if isinstance(obj.get("usage"), dict) else None
    content = None
    choices = obj.get("choices")
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        delta = choices[0].get("delta")
        if isinstance(delta, dict) and isinstance(delta.get("content"), str) and delta["content"]:
            content = delta["content"]
    return Chunk(payload, content, usage)


class ChatStream:
    """An open streaming chat completion. Iterate events(); the owner must aclose()."""

    def __init__(self, response: httpx.Response) -> None:
        self._response = response

    async def events(self) -> AsyncIterator[StreamEvent]:
        """Yield parsed events as they arrive.

        A transport failure while reading (timeout, decoding error, ...) ends
        the iteration like an early EOF; the consumer decides what that means.
        Stopping at a terminal event (Done/StreamError) is the consumer's job.
        """
        parser = SseParser()
        try:
            async for raw in self._response.aiter_bytes():
                for payload in parser.feed(raw):
                    yield parse_event(payload)
        except httpx.RequestError:
            # TransportError, DecodingError, TooManyRedirects: the stream is gone.
            return

    async def aclose(self) -> None:
        await self._response.aclose()
