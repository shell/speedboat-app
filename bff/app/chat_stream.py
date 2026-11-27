import asyncio
import json
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass

import anyio
import httpx

from .errors import ApiError, error_body, normalize_stream_error
from .sse import SseParser

DONE_FRAME = b"data: [DONE]\n\n"


def _dropped_error() -> ApiError:
    return ApiError("upstream_dropped", 502, "The upstream stream ended before completion.", True)


@dataclass
class StreamStats:
    model_label: str
    started_at: float
    first_token_at: float | None = None
    chunks: int = 0
    usage: dict | None = None
    outcome: str = "upstream_dropped"
    error_type: str | None = None
    injected: bool = False


def _frame(payload: str) -> bytes:
    return b"".join(b"data: " + line.encode() + b"\n" for line in payload.split("\n")) + b"\n"


def sse_error_event(err: ApiError, request_id: str) -> bytes:
    return b"data: " + json.dumps(error_body(err, request_id)).encode() + b"\n\n"


def _observe(payload: str, stats: StreamStats, clock: Callable[[], float]) -> dict | None:
    """Update stats from one payload; return the upstream `error` object if it is an error event."""
    try:
        obj = json.loads(payload)
    except ValueError:
        return None
    if not isinstance(obj, dict):
        return None
    if isinstance(obj.get("error"), dict):
        return obj["error"]
    if isinstance(obj.get("usage"), dict):
        stats.usage = obj["usage"]
    choices = obj.get("choices")
    if not (isinstance(choices, list) and choices and isinstance(choices[0], dict)):
        return None
    delta = choices[0].get("delta")
    if isinstance(delta, dict) and isinstance(delta.get("content"), str) and delta["content"]:
        if stats.first_token_at is None:
            stats.first_token_at = clock()
        stats.chunks += 1
    return None


async def relay_stream(
    upstream: httpx.Response,
    stats: StreamStats,
    *,
    request_id: str,
    drop_after: int | None,
    on_finish: Callable[[StreamStats], None],
    clock: Callable[[], float] = time.monotonic,
) -> AsyncIterator[bytes]:
    """Re-emit upstream SSE payloads; end with [DONE] or a single error event.

    `stats.outcome` stays "upstream_dropped" unless [DONE] arrives, upstream
    sends an in-stream error event ("upstream_error", relayed as our normalized
    envelope, never raw), or the client goes away. The upstream response is always closed and `on_finish` always
    runs exactly once.
    """
    parser = SseParser()
    final = False  # outcome decided; an abort while sending the last frame keeps it
    try:
        try:
            if drop_after is not None and drop_after <= 0:
                stats.injected = True
            else:
                async for raw in upstream.aiter_bytes():
                    for payload in parser.feed(raw):
                        if payload == "[DONE]":
                            stats.outcome = "completed"
                            final = True
                            yield DONE_FRAME
                            return
                        upstream_err = _observe(payload, stats, clock)
                        if upstream_err is not None:
                            err = normalize_stream_error(upstream_err)
                            stats.outcome = "upstream_error"
                            stats.error_type = err.type
                            final = True
                            yield sse_error_event(err, request_id)
                            return
                        yield _frame(payload)
                        if drop_after is not None and stats.chunks >= drop_after:
                            stats.injected = True
                            break
                    if stats.injected:
                        break
        except httpx.RequestError:
            # TransportError, DecodingError, TooManyRedirects: the stream is gone.
            pass
        # Upstream ended without [DONE], failed mid-stream, or a drop was injected.
        err = _dropped_error()
        stats.outcome = "upstream_dropped"
        stats.error_type = err.type
        final = True
        yield sse_error_event(err, request_id)
    except (asyncio.CancelledError, GeneratorExit):
        if not final:
            stats.outcome = "client_aborted"
        raise
    finally:
        # Starlette cancels the streaming task on disconnect; shield so the
        # close is not itself cancelled and the connection returns to the pool.
        with anyio.CancelScope(shield=True):
            await upstream.aclose()
        on_finish(stats)
