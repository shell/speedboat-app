# BFF chat boundaries — Implementation Plan

**Goal:** Address review findings 1a/2f/1c (chat/ consumes raw httpx + Parasail internals) and 2a
(routes/chat.py orchestrates the chat feature; gauge inc/dec split across files; mixed clocks).
Pure internal refactor: no change to HTTP API, SSE output, error envelope, metric names/labels,
log event names/fields.

**Spec:** this plan (derived from the bff/app re-review; no separate spec document).

## Global Constraints

- Working dir: `speedboat-app/` (git repo, branch `feat/playground`). Run tests with
  `cd bff && .venv/bin/pytest -q`. All existing behaviour must stay green; adapt tests only where an
  internal signature moved, never weaken an assertion.
- Externally observable behaviour is frozen: SSE bytes sent to the browser (incl. `data: [DONE]`,
  error frames `{"error":{type,code,message,request_id,retryable}}`), HTTP status codes, metric names
  and labels, log event names and fields (`chat.stream_end`, `chat.telemetry_failed`).
- Never log or put prompt/response text, the API key or Authorization values in logs or metric labels.
- Python 3.12, stdlib + existing deps only (fastapi, httpx, anyio, prometheus_client). No new deps.
- Imports: stdlib, third-party, local groups, each sorted.
- Commit messages: conventional style `refactor(bff): …`, ending with
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Do not push.

---

### Task 1: Parasail stream yields typed events; chat/ stops knowing httpx and Parasail internals

**Problem.** `ParasailClient.open_chat_stream` returns a raw `httpx.Response`. `chat/stream.py` then
iterates `aiter_bytes()`, runs `SseParser`, compares payloads with `parasail.constants.STREAM_DONE`,
calls `parasail.stream.parse_chunk` and `parasail.errors.normalize_stream_error`, and catches
`httpx.RequestError`. Usage is kept as a raw dict in `Chunk`/`StreamStats` and parsed later in
`chat/telemetry.py` via `parse_usage`.

**Target design — `bff/app/parasail/stream.py`** (owns the upstream wire format):

```python
@dataclass(frozen=True)
class Usage:                      # unchanged
    prompt_tokens: int | None = None
    completion_tokens: int | None = None

@dataclass(frozen=True)
class Chunk:
    payload: str                  # raw SSE data payload, relayed to the browser verbatim
    content: str | None = None    # non-empty delta text, if any
    usage: Usage | None = None    # parsed once here (final chunk with include_usage)

@dataclass(frozen=True)
class Done: ...                   # upstream sent the [DONE] terminator

@dataclass(frozen=True)
class StreamError:
    error: ApiError               # in-stream {"error": {...}} frame, already normalized

StreamEvent = Chunk | Done | StreamError

def parse_event(payload: str) -> StreamEvent: ...   # pure; replaces parse_chunk

class ChatStream:
    """An open streaming chat completion. Iterate events(); the owner must aclose()."""
    def __init__(self, response: httpx.Response) -> None: ...
    async def events(self) -> AsyncIterator[StreamEvent]: ...
    async def aclose(self) -> None: ...
```

- `parse_event`: `payload == STREAM_DONE` → `Done()`. Non-JSON or non-object JSON →
  `Chunk(payload)` (relayed as-is, not counted — today's behaviour). Object with dict `error` →
  `StreamError(normalize_stream_error(obj["error"]))`. Otherwise `Chunk(payload, content, usage)`
  where `usage` is the parsed `Usage` when `obj["usage"]` is a dict, else `None`; content extraction
  rules unchanged from today's `parse_chunk`. Keep the `_count` validation of token counts (the
  existing `parse_usage` logic may stay as a private helper).
- `ChatStream.events()`: `SseParser` over `response.aiter_bytes()`, yielding `parse_event(p)` for
  each payload. `httpx.RequestError` while reading (TransportError, DecodingError, …) ends the
  iteration quietly — a cut stream looks like an early EOF; the consumer decides what that means.
  It yields whatever arrives; stopping on a terminal event (`Done`/`StreamError`) is the consumer's
  job.
- `ChatStream.aclose()`: closes the response. Cancellation shielding stays in the relay (it is the
  relay that runs inside Starlette's cancellable task).
- `ParasailClient.open_chat_stream(...) -> ChatStream` (wraps the successful response; error paths
  unchanged).
- Export `ChatStream, Chunk, Done, StreamError, StreamEvent, Usage` from `parasail/__init__.py`.

**Target design — `bff/app/chat/stream.py`** (owns the browser-facing relay):

- `relay_stream(stream: ChatStream, stats, *, request_id, drop_after, on_finish, clock)` iterates
  `stream.events()` (wrapped in `contextlib.aclosing`) and matches on event type:
  `Done` → outcome COMPLETED, yield `DONE_FRAME`, stop; `StreamError` → outcome UPSTREAM_ERROR,
  `error_type`, one error frame, stop; `Chunk` → update stats (usage, TTFT, chunk count — same rules
  as today's `_observe`), yield `encode_data_event(chunk.payload)`, apply `drop_after` exactly as
  today. Iteration ending without a terminal event → UPSTREAM_DROPPED + dropped error frame (today's
  behaviour, including for mid-stream `httpx.RequestError`). Abort/cancel handling, `final` flag,
  shielded `await stream.aclose()` in `finally`, and exactly-once `on_finish` are unchanged.
- `DONE_FRAME` is the browser contract: define it locally as `encode_data_event("[DONE]")` with a
  one-line comment that it is our OpenAI-compatible terminator for the web client (deliberately not
  imported from the parasail package — different contract, same marker).
- `StreamStats.usage: Usage | None`.
- After this task, nothing under `bff/app/chat/` imports `httpx` or any `parasail.<submodule>`;
  chat/ imports Parasail names only via `from ..parasail import …`.
- `chat/telemetry.py`: drop `parse_usage`; read `stats.usage` (a `Usage` or `None`) directly.

**Tests.**
- `tests/test_parasail_stream.py`: replace `parse_chunk`/`parse_usage` tests with `parse_event` tests
  covering: `[DONE]` → Done; content delta; usage-only final chunk (parsed `Usage`, malformed counts
  → None); non-JSON and non-object JSON → `Chunk(payload)` with no content/usage; error frame →
  `StreamError` whose `error.type` matches today's normalization. Add `ChatStream.events()` tests:
  frames split across byte boundaries; a mid-stream `httpx.ReadTimeout` ends iteration without
  raising; `aclose()` closes the underlying response.
- `tests/test_chat_stream.py`: keep every existing test and assertion; only change how the upstream
  is passed (`ChatStream(httpx.Response(200, content=agen()))`) and `upstream.is_closed` checks.
- `tests/test_chat_telemetry.py`: construct `StreamStats.usage` as `Usage(...)`.
- Full suite green.

**Commit:** one commit, `refactor(bff): parasail stream yields typed events to the chat relay`.

---

### Task 2: Chat service owns the chat feature; the route only does HTTP

**Problem.** `routes/chat.py` loads the catalog, builds `StreamStats`, looks up pricing, opens the
upstream stream, increments `llm_active_streams`, defines the telemetry-safe `on_finish`, and wires
the relay. The gauge is incremented in the route but decremented in `chat/telemetry.finish_stream`.
`started_at`/`now` use `time.monotonic()` in the route while the relay uses its injected `clock`.

**Target design — new `bff/app/chat/service.py`:**

```python
class ChatService:
    def __init__(self, *, parasail: ParasailClient, catalog: ModelCatalog, metrics: Metrics,
                 clock: Callable[[], float] = time.monotonic) -> None: ...

    async def start(self, payload: dict, *, faults: Faults, request_id: str) -> AsyncIterator[bytes]:
        """Open the upstream stream and return the browser-facing SSE byte stream.

        Raises ApiError before any byte is produced (catalog/upstream pre-stream failures), so the
        route answers with a JSON envelope. `payload` is the validated request body (has "model").
        """
```

- `start` does, in order: `started_at = clock()`; `await catalog.ensure_loaded()`; build
  `StreamStats(model_label=catalog.label_for(model), started_at=started_at)` and look up pricing
  (both before opening upstream so a failure there cannot leak the response);
  `stream = await parasail.open_chat_stream(payload, simulate=faults.simulate)`;
  `metrics.llm_active_streams.inc()`; return `relay_stream(stream, stats, request_id=…,
  drop_after=faults.drop_after, on_finish=…, clock=self._clock)`.
- The `on_finish` callback (a private method or closure) calls `finish_stream(stats, metrics=…,
  pricing=…, now=self._clock(), request_id=…)`; on any exception it logs
  `chat.telemetry_failed` at ERROR with `request_id` and `error_type=type(e).__name__` (as today);
  and in a `finally` it does `metrics.llm_active_streams.dec()`. It must never raise.
- `chat/telemetry.finish_stream` no longer touches `llm_active_streams` (its `try/finally` goes);
  it only records outcome metrics and logs `chat.stream_end`. Increment and decrement of the gauge
  now both live in `chat/service.py`.
- `main.py` builds `ChatService(parasail=…, catalog=…, metrics=…)` and sets `app.state.chat`.
- `routes/chat.py` handler becomes: `parse_faults(...)`, `await request.app.state.chat.start(
  body.model_dump(exclude_none=True), faults=faults, request_id=request_id_var.get())`, return
  `StreamingResponse(..., media_type=SSE_MEDIA_TYPE, headers=SSE_HEADERS)`. `ChatRequest`/
  `ChatMessage` stay in the route module. The route no longer imports `time`, `logging`,
  `log_event`, `StreamStats`, `relay_stream` or `finish_stream`.

**Tests.**
- New `tests/test_chat_service.py` (unit, with an `httpx.MockTransport`-backed `ParasailClient`, a
  real `ModelCatalog`, a fresh `CollectorRegistry` `Metrics`, and a fake clock):
  gauge is 1 while a stream is open and 0 after it is fully consumed; gauge stays 0 when
  `open_chat_stream` raises (pre-stream upstream error propagates as `ApiError`); when
  `finish_stream` raises, the gauge still returns to 0 and `chat.telemetry_failed` is logged; with a
  fake clock, `chat.stream_end` `duration_ms`/`ttft_ms` come from that single clock.
- Move the gauge assertions out of `tests/test_chat_telemetry.py` unit tests
  (`test_completed_stream_metrics` gauge lines, `test_active_streams_decremented_even_if_metric_op_raises`)
  into the service tests; keep the end-to-end `test_active_streams_returns_to_zero` and
  `test_telemetry_failure_does_not_break_stream` (adjust its monkeypatch target if it moved).
- Full suite green.

**Commit:** one commit, `refactor(bff): chat service owns stream lifecycle; route only does HTTP`.
