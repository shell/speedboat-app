import asyncio
import json
import time
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing
from dataclasses import dataclass
from enum import StrEnum

import anyio

from ..errors import ApiError, ErrorType, error_body
from ..http_utils.sse import encode_data_event
from ..parasail import ChatStream, Chunk, Done, StreamError, Usage

# Our OpenAI-compatible terminator for the web client (same marker as upstream, different contract).
DONE_FRAME = encode_data_event("[DONE]")


def _dropped_error() -> ApiError:
    return ApiError(ErrorType.UPSTREAM_DROPPED, 502, "The upstream stream ended before completion.", True)


class StreamOutcome(StrEnum):
    COMPLETED = "completed"
    CLIENT_ABORTED = "client_aborted"
    UPSTREAM_DROPPED = "upstream_dropped"
    UPSTREAM_ERROR = "upstream_error"


@dataclass
class StreamStats:
    model_label: str
    started_at: float
    first_token_at: float | None = None
    chunks: int = 0
    usage: Usage | None = None
    outcome: StreamOutcome = StreamOutcome.UPSTREAM_DROPPED
    error_type: ErrorType | None = None
    injected: bool = False


def sse_error_event(err: ApiError, request_id: str) -> bytes:
    return encode_data_event(json.dumps(error_body(err, request_id)))


def _observe(chunk: Chunk, stats: StreamStats, clock: Callable[[], float]) -> None:
    """Update stats from one relayed chunk."""
    if chunk.usage is not None:
        stats.usage = chunk.usage
    if chunk.content:
        if stats.first_token_at is None:
            stats.first_token_at = clock()
        stats.chunks += 1


async def relay_stream(
    stream: ChatStream,
    stats: StreamStats,
    *,
    request_id: str,
    drop_after: int | None,
    on_finish: Callable[[StreamStats], None],
    clock: Callable[[], float] = time.monotonic,
) -> AsyncIterator[bytes]:
    """Re-emit upstream stream events as SSE frames; end with [DONE] or a single error event.

    `stats.outcome` stays "upstream_dropped" unless the upstream completes,
    sends an in-stream error ("upstream_error", relayed as our normalized
    envelope, never raw), or the client goes away. The upstream stream is
    always closed and `on_finish` always runs exactly once.
    """
    final = False  # outcome decided; an abort while sending the last frame keeps it
    try:
        if drop_after is not None and drop_after <= 0:
            stats.injected = True
        else:
            async with aclosing(stream.events()) as events:
                async for event in events:
                    match event:
                        case Done():
                            stats.outcome = StreamOutcome.COMPLETED
                            final = True
                            yield DONE_FRAME
                            return
                        case StreamError(error=err):
                            stats.outcome = StreamOutcome.UPSTREAM_ERROR
                            stats.error_type = err.type
                            final = True
                            yield sse_error_event(err, request_id)
                            return
                        case Chunk():
                            _observe(event, stats, clock)
                            yield encode_data_event(event.payload)
                            if drop_after is not None and stats.chunks >= drop_after:
                                stats.injected = True
                                break
        # Upstream ended without [DONE] (or failed mid-stream), or a drop was injected.
        err = _dropped_error()
        stats.outcome = StreamOutcome.UPSTREAM_DROPPED
        stats.error_type = err.type
        final = True
        yield sse_error_event(err, request_id)
    except (asyncio.CancelledError, GeneratorExit):
        if not final:
            stats.outcome = StreamOutcome.CLIENT_ABORTED
        raise
    finally:
        # Starlette cancels the streaming task on disconnect; shield so the
        # close is not itself cancelled and the connection returns to the pool.
        with anyio.CancelScope(shield=True):
            await stream.aclose()
        on_finish(stats)
