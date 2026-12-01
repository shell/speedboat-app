import asyncio
import json
import time
from collections.abc import AsyncGenerator, Callable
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
    drop_error: ApiError | None = None,
) -> AsyncGenerator[bytes, None]:
    """Re-emit upstream stream events as SSE frames; end with [DONE] or a single error event.

    `stats.outcome` stays "upstream_dropped" unless the upstream completes,
    sends an in-stream error ("upstream_error", relayed as our normalized
    envelope, never raw), or the client goes away. The upstream stream is
    always closed and `on_finish` always runs exactly once.

    An injected drop (`drop_after`) ends with `drop_error` when given (a simulated upstream error arriving
    mid-stream, outcome "upstream_error"), else with the generic "upstream_dropped" error.
    """
    final = False  # outcome decided; an abort while sending the last frame keeps it
    try:
        if drop_after is not None and drop_after <= 0:
            stats.injected = True
        else:
            async with aclosing(stream.events()) as events:
                async for event in events:
                    match event:
                        case Done() if drop_after is not None:
                            # The answer was shorter than N: still inject the drop (in place of [DONE]),
                            # so the fault fires on every request while it is set.
                            stats.injected = True
                            break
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
        err = drop_error if stats.injected and drop_error is not None else _dropped_error()
        stats.outcome = (
            StreamOutcome.UPSTREAM_DROPPED if err.type == ErrorType.UPSTREAM_DROPPED else StreamOutcome.UPSTREAM_ERROR
        )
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


class RelayStream:
    """The browser-facing SSE byte stream for one chat completion.

    Iterate it to relay; always aclose() it. aclose() is idempotent and guarantees the upstream
    stream is closed and on_finish runs exactly once — also when iteration never started."""

    def __init__(
        self,
        stream: ChatStream,
        stats: StreamStats,
        *,
        request_id: str,
        drop_after: int | None,
        on_finish: Callable[[StreamStats], None],
        clock: Callable[[], float] = time.monotonic,
        drop_error: ApiError | None = None,
    ) -> None:
        self._stream = stream
        self._stats = stats
        self._on_finish = on_finish
        self._gen = relay_stream(
            stream,
            stats,
            request_id=request_id,
            drop_after=drop_after,
            on_finish=on_finish,
            clock=clock,
            drop_error=drop_error,
        )
        self._started = False
        self._closed = False

    def __aiter__(self) -> "RelayStream":
        return self

    async def __anext__(self) -> bytes:
        if self._closed:
            raise StopAsyncIteration  # never touch the generator after close: on_finish must not run twice
        # From here on the generator's own finally owns cleanup.
        self._started = True
        return await self._gen.__anext__()

    async def aclose(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._started:
            await self._gen.aclose()  # runs the generator's finally; a no-op if it already finished
            return
        # Never started: closing an unstarted generator skips its finally, so clean up here.
        # Nothing before on_finish may be interrupted by a cancellation of the caller.
        self._stats.outcome = StreamOutcome.CLIENT_ABORTED
        try:
            with anyio.CancelScope(shield=True):
                await self._stream.aclose()
        finally:
            self._on_finish(self._stats)
        await self._gen.aclose()  # mark it closed so a late __anext__ ends instead of relaying
