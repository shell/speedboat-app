# BFF leftovers + stream cleanup — Implementation Plan

**Goal:** Finish the bff/app re-review: 2e (app-specific fault header names live in the "generic"
`http_utils/constants.py`; `dashboard.py` is observability but sits at the app root), 3g (the
dashboard hardcodes the chat route path and its CLI reads env directly), 1d (`main.py` builds the
Parasail HTTP client with Parasail's timeouts), and the deferred stream-cleanup leak (an SSE relay
generator that is never iterated never runs its `finally`, so the upstream connection and the
`llm_active_streams` gauge leak — reachable on ASGI ≥ 2.4 servers where `send(http.response.start)`
raising `OSError` becomes `ClientDisconnect` before iteration starts).

**Spec:** this plan (derived from the bff/app re-review; no separate spec document).

## Global Constraints

- Working dir: `speedboat-app/` (git repo, branch `feat/playground`). Run tests with
  `cd bff && .venv/bin/pytest -q` (baseline 169 passing). All existing behaviour must stay green;
  adapt tests only where an import path/signature moved, never weaken an assertion.
- Externally observable behaviour is frozen (except the leak fix, which only adds cleanup on a path
  that previously leaked): HTTP routes, statuses, bodies, `/api/config` `dashboard_url` (byte-identical
  URL for the same base), error envelopes, SSE bytes, fault header names and gating, metric names and
  label values, log event names and fields, `X-Request-ID` behaviour.
- Never log or put prompt/response text, the API key or Authorization values in logs or metric labels.
- Python 3.12, stdlib + existing deps only. No new deps.
- Imports: stdlib, third-party, local groups, each sorted.
- Commit messages: conventional style `refactor(bff): …` / `fix(bff): …`, each carrying the
  Co-Authored-By trailer its committing agent's harness assigns. Do not push.

---

### Task 1: Fault header names belong to `faults.py`

**Problem.** `SIMULATE_HEADER = "X-Debug-Simulate"` and `DROP_AFTER_HEADER = "X-Debug-Drop-After"`
are app-specific (dev fault injection) but live in `bff/app/http_utils/constants.py`, whose docstring
says "Generic HTTP constants".

**Target design.**
- Move both constants (and their "Dev-only fault injection (honored only when
  BFF_ENABLE_FAULTS=true)" comment) into `bff/app/faults.py` as module-level constants; remove them
  from `http_utils/constants.py`.
- Update every importer in `bff/app` and `bff/tests` (grep `SIMULATE_HEADER|DROP_AFTER_HEADER`) to
  import from `app.faults` / `.faults`.

**Tests.** Existing fault tests (`test_faults.py`, `test_route_deps.py`, route tests) stay green with
only their import lines changed. Full suite green.

**Commit:** `refactor(bff): fault header names live with the fault parser`.

---

### Task 2: Dashboard moves to `obs/`; chat route path shared; CLI uses `Settings`

**Problem.** `bff/app/dashboard.py` is observability presentation at the app root; its first panel
hardcodes `route="/api/chat/completions"` (must match the route decorator in `routes/chat.py`); its
`__main__` reads `PROMETHEUS_PUBLIC_URL` from `os.environ` with its own default.

**Target design.**
- `git mv bff/app/dashboard.py bff/app/obs/dashboard.py`.
- `bff/app/routes/chat.py`: `CHAT_COMPLETIONS_ROUTE = "/api/chat/completions"`, used by
  `@router.post(CHAT_COMPLETIONS_ROUTE)`.
- `bff/app/obs/dashboard.py` stays free of `app.routes` imports at module level:
  `def panels(chat_route: str) -> list[tuple[str, str]]` builds the six panels (the first uses
  `chat_route` in its label selector; the other five unchanged, same order and titles);
  `build_dashboard_url(base_url: str, *, chat_route: str, range_input: str = "15m") -> str` uses
  `panels(chat_route)`. Remove the module-level `PANELS` constant.
- `bff/app/routes/meta.py`: `build_dashboard_url(settings.prometheus_public_url,
  chat_route=CHAT_COMPLETIONS_ROUTE)` (import the constant from `.chat`).
- CLI: `bff/app/obs/dashboard.py`'s `if __name__ == "__main__":` block imports (inside the block)
  `Settings` and `CHAT_COMPLETIONS_ROUTE`, reads `Settings.from_env(os.environ).prometheus_public_url`
  and falls back to a named module constant `LOCAL_PROMETHEUS_URL = "http://localhost:9091"` with a
  comment (the compose-published Prometheus, for running the CLI on a dev machine).
- `README.md`: `python -m app.dashboard` → `python -m app.obs.dashboard`.

**Tests.**
- `tests/test_dashboard.py`: import from `app.obs.dashboard`; keep both existing tests (pass
  `chat_route="/api/chat/completions"`); add a test that the first panel's expr contains the
  `chat_route` passed in.
- `tests/test_config_route.py`: expected `dashboard_url` built with
  `build_dashboard_url("http://localhost:9091", chat_route=CHAT_COMPLETIONS_ROUTE)` — and add one
  assertion against a literal substring `route%3D%22%2Fapi%2Fchat%2Fcompletions%22` (URL-encoded
  `route="/api/chat/completions"`) in the returned URL, so the public URL is pinned, not just
  self-consistent.
- Full suite green.

**Commit:** `refactor(bff): dashboard lives in obs and takes the chat route from its owner`.

---

### Task 3: `ParasailClient.create()` owns its HTTP client

**Problem.** `bff/app/main.py` builds `httpx.AsyncClient(base_url=…, transport=…,
timeout=DEFAULT_TIMEOUT)` itself (importing `parasail.constants.DEFAULT_TIMEOUT`) and closes it in the
lifespan — Parasail transport knowledge in the composition root.

**Target design** (`bff/app/parasail/client.py`):

```python
@classmethod
def create(
    cls,
    base_url: str,
    api_key: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    request_id: Callable[[], str | None] = lambda: None,
    on_result: ResultHook = lambda endpoint, status: None,
) -> "ParasailClient":
    """Build a client with its own httpx.AsyncClient (Parasail timeouts); close it with aclose()."""

async def aclose(self) -> None:
    """Close the underlying HTTP client."""
```

- `create` builds `httpx.AsyncClient(base_url=base_url, transport=transport, timeout=DEFAULT_TIMEOUT)`
  and passes it with the other args to `__init__` (constructor unchanged — tests keep injecting their
  own `AsyncClient`).
- `bff/app/main.py`: `parasail = ParasailClient.create(settings.parasail_base_url,
  settings.parasail_api_key, transport=transport, request_id=…, on_result=…)`; lifespan does
  `await parasail.aclose()`; the `from .parasail.constants import DEFAULT_TIMEOUT` import is gone
  (`httpx` stays imported only for the `transport` type annotation).

**Tests** (`tests/test_parasail_client.py`): `create(...)` with a `MockTransport` makes a working
`get_models` call against `base_url` (request URL starts with the given base) and its underlying
client uses `DEFAULT_TIMEOUT` (`client._client.timeout == DEFAULT_TIMEOUT` is acceptable here);
`aclose()` closes it (`client._client.is_closed`). Full suite green.

**Commit:** `refactor(bff): ParasailClient.create builds and owns its HTTP client`.

---

### Task 4: An SSE relay that never starts still cleans up

**Problem.** `ChatService.start` opens the upstream stream, increments `llm_active_streams`, and
returns the `relay_stream(...)` async generator; `routes/chat.py` wraps it in a `StreamingResponse`.
All cleanup (shielded `stream.aclose()`, exactly-once `on_finish` → `finish_stream` + gauge
decrement) lives in the generator's `finally`. If the response fails before the first `__anext__`
(e.g. ASGI ≥ 2.4: `send(http.response.start)` raises `OSError` → Starlette raises `ClientDisconnect`),
the generator never starts, its `finally` never runs, and closing an unstarted async generator does not
run it either → upstream connection held, gauge stuck at +1, no `chat.stream_end`. Separately, when a
started generator is abandoned at a `yield` (client gone while a frame is being sent), cleanup today
waits for the async-generator finalizer instead of running deterministically.

**Target design.**
- `bff/app/chat/stream.py`: new class

  ```python
  class RelayStream:
      """The browser-facing SSE byte stream for one chat completion.

      Iterate it to relay; always aclose() it. aclose() is idempotent and guarantees the upstream
      stream is closed and on_finish runs exactly once — also when iteration never started."""

      def __init__(self, stream: ChatStream, stats: StreamStats, *, request_id: str,
                   drop_after: int | None, on_finish: Callable[[StreamStats], None],
                   clock: Callable[[], float] = time.monotonic) -> None: ...
      def __aiter__(self) -> "RelayStream": ...
      async def __anext__(self) -> bytes: ...
      async def aclose(self) -> None: ...
  ```

  It owns a `relay_stream(...)` generator (unchanged — keep it, and keep its tests). `__anext__`
  marks the relay started *before* delegating to the generator's `__anext__`. `aclose()`:
  if started → `await gen.aclose()` (the generator's own `finally` does the cleanup; closing a
  finished generator is a no-op). If never started and not already closed → set
  `stats.outcome = StreamOutcome.CLIENT_ABORTED`, shielded `await stream.aclose()`
  (`anyio.CancelScope(shield=True)`), then `on_finish(stats)`; also `await gen.aclose()` so the
  generator is marked closed. A second `aclose()` does nothing. `on_finish` therefore runs exactly
  once on every path.
- `bff/app/chat/service.py`: `ChatService.start` returns `RelayStream(...)` (same arguments it passes
  to `relay_stream` today); return annotation `RelayStream`.
- New `bff/app/routes/streaming.py`:

  ```python
  class ClosingStreamingResponse(StreamingResponse):
      """StreamingResponse that always acloses its body iterator, even if streaming never began."""

      async def __call__(self, scope, receive, send) -> None:
          try:
              await super().__call__(scope, receive, send)
          finally:
              aclose = getattr(self.body_iterator, "aclose", None)
              if aclose is not None:
                  with anyio.CancelScope(shield=True):
                      await aclose()
  ```

- `bff/app/routes/chat.py` returns `ClosingStreamingResponse(...)` instead of `StreamingResponse`
  (same `media_type`/`headers`).

**Tests.**
- `tests/test_chat_stream.py` (unit, `RelayStream`): never iterated + `aclose()` → underlying
  `httpx.Response` closed, `on_finish` called exactly once with outcome `client_aborted`; second
  `aclose()` → still once. Iterated to completion (`[DONE]`) then `aclose()` → `on_finish` once total,
  outcome `completed`. Iterated one frame then `aclose()` → once, `client_aborted`, upstream closed.
- `tests/test_chat_service.py` (the leak repro, end to end through the real service):
  `stream = await service.start(...)`, gauge is 1; call
  `ClosingStreamingResponse(stream, media_type=SSE_MEDIA_TYPE)` as an ASGI app with
  `scope = {"type": "http", "asgi": {"spec_version": "2.4"}, ...}` and a `send` that raises `OSError`
  on `http.response.start`; the call raises (`ClientDisconnect` or `OSError` — accept either); then
  the gauge is 0 and exactly one `chat.stream_end` with outcome `client_aborted` was logged. Show
  this test RED on the pre-fix code (gauge stays 1) before implementing.
- `tests/test_route_streaming.py` (or within the above): `ClosingStreamingResponse` acloses a plain
  async-generator body after a normal full response too (no double cleanup problems).
- Existing tests (`test_chat_route.py`, `test_chat_stream.py`, `test_chat_telemetry.py` incl.
  `test_active_streams_returns_to_zero`) stay green unchanged.
- Full suite green, output pristine (no "coroutine was never awaited" / unclosed-generator warnings).

**Commit:** `fix(bff): close the upstream and release the gauge when a chat stream never starts`.
