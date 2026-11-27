import asyncio
from enum import StrEnum
import json
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass

import anyio
import httpx

from ..errors import ApiError, error_body
from ..http_utils.sse import SseParser, encode_data_event
from ..parasail.constants import STREAM_DONE
from ..parasail.errors import normalize_stream_error
from ..parasail.stream import parse_chunk

DONE_FRAME = encode_data_event(STREAM_DONE)


def _dropped_error() -> ApiError:
    return ApiError("upstream_dropped", 502, "The upstream stream ended before completion.", True)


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
    usage: dict | None = None
    outcome: StreamOutcome = StreamOutcome.UPSTREAM_DROPPED
    error_type: str | None = None
    injected: bool = False


def sse_error_event(err: ApiError, request_id: str) -> bytes:
    return encode_data_event(json.dumps(error_body(err, request_id)))


def _observe(payload: str, stats: StreamStats, clock: Callable[[], float]) -> dict | None:
    """Update stats from one payload; return the upstream error object if it is one."""
    chunk = parse_chunk(payload)
    if chunk is None:
        return None
    if chunk.error is not None:
        return chunk.error
    if chunk.usage is not None:
        stats.usage = chunk.usage
    if chunk.content:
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
                        if payload == STREAM_DONE:
                            stats.outcome = StreamOutcome.COMPLETED
                            final = True
                            yield DONE_FRAME
                            return
                        upstream_err = _observe(payload, stats, clock)
                        if upstream_err is not None:
                            err = normalize_stream_error(upstream_err)
                            stats.outcome = StreamOutcome.UPSTREAM_ERROR
                            stats.error_type = err.type
                            final = True
                            yield sse_error_event(err, request_id)
                            return
                        yield encode_data_event(payload)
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
            await upstream.aclose()
        on_finish(stats)
