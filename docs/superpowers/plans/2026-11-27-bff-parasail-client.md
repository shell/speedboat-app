# BFF Parasail client decoupling — Implementation Plan

**Goal:** Address review findings 2b (`ParasailClient` takes the app-wide `Metrics`, pre-creates and
increments `upstream_requests_total` itself, and reads `obs.request_id.request_id_var`) and 3a
(`get_models` and `open_chat_stream` duplicate the send / count / normalize sequence). Pure internal
refactor.

**Spec:** this plan (derived from the bff/app re-review; no separate spec document).

## Global Constraints

- Working dir: `speedboat-app/` (git repo, branch `feat/playground`). Run tests with
  `cd bff && .venv/bin/pytest -q` (baseline 154 passing). All existing behaviour must stay green;
  adapt tests only where a constructor/signature moved, never weaken an assertion.
- Externally observable behaviour is frozen: error envelopes (type, status, message, retryable),
  SSE bytes, HTTP status codes, the `X-Request-ID` header forwarded upstream (present iff a request
  id is set), the `Authorization: Bearer <key>` header, `upstream_requests_total{endpoint,status}`
  names, label values and pre-created-at-0 series (endpoints `models`, `chat` × `TRACKED_STATUSES`),
  log event names and fields.
- Never log or put prompt/response text, the API key or Authorization values in logs or metric labels.
- Python 3.12, stdlib + existing deps only. No new deps.
- Imports: stdlib, third-party, local groups, each sorted.
- Commit messages: conventional style `refactor(bff): …`, each carrying the Co-Authored-By trailer
  its committing agent's harness assigns. Do not push.

---

### Task 1: `ParasailClient` knows only Parasail — metrics and request id are injected

**Problem.** `bff/app/parasail/client.py` imports `obs.metrics.Metrics` and
`obs.request_id.request_id_var`; its constructor pre-creates `upstream_requests_total` series and
`_count` increments them.

**Target design.**
- `bff/app/parasail/client.py` imports nothing from `app.obs`. Constructor:

  ```python
  ResultHook = Callable[[str, str], None]   # (endpoint label, status label)

  class ParasailClient:
      def __init__(
          self,
          client: httpx.AsyncClient,
          api_key: str,
          *,
          request_id: Callable[[], str | None] = lambda: None,
          on_result: ResultHook = lambda endpoint, status: None,
      ) -> None: ...
  ```

  `_headers()` uses `self._request_id()` (header set only when it returns a truthy id). Every place
  that called `self._count(endpoint, status)` calls `self._on_result(endpoint, status)` instead, with
  the same arguments (`str(resp.status_code)` or `TRANSPORT_ERROR_STATUS`). No series pre-creation in
  the client.
- `bff/app/parasail/constants.py`: add `ENDPOINTS = (ENDPOINT_MODELS, ENDPOINT_CHAT)` next to the
  existing endpoint labels. `TRACKED_STATUSES` / `TRANSPORT_ERROR_STATUS` stay (the client owns the
  label vocabulary it reports).
- `bff/app/parasail/__init__.py`: also export `ENDPOINTS` and `TRACKED_STATUSES` (re-exported from
  `.constants`) so `main.py` needs no submodule import for them.
- `bff/app/obs/metrics.py`: new generic helper (knows nothing about Parasail):

  ```python
  def upstream_result_counter(
      metrics: Metrics, endpoints: Iterable[str], statuses: Iterable[str]
  ) -> Callable[[str, str], None]:
      """Pre-create upstream_requests_total{endpoint,status} at 0 (so alerts see the first
      401/429/5xx as a 0 -> 1 step) and return the hook that counts one upstream result."""
  ```

- `bff/app/main.py` wires it: `ParasailClient(http_client, settings.parasail_api_key,
  request_id=request_id_var.get, on_result=upstream_result_counter(metrics, ENDPOINTS,
  TRACKED_STATUSES))`.

**Tests.**
- New `tests/test_parasail_client.py` (unit, `httpx.MockTransport`, no `Metrics`):
  `on_result` receives `("models", "200")` on success, `("models", "429")` on a 429, and
  `("chat", "error")` when the transport raises `httpx.ConnectError`; the upstream request carries
  `X-Request-ID: <id>` when the provider returns an id and no `X-Request-ID` header when it returns
  `None`; `Authorization` is `Bearer <key>`.
- Unit test for `upstream_result_counter`: after creation every endpoint × status series exists at 0
  in a fresh `CollectorRegistry`; calling the hook increments exactly that series.
- `tests/test_parasail_catalog.py`, `tests/test_chat_service.py`: construct `ParasailClient` with the
  new signature (pass `on_result` wired to their `Metrics` only where a test asserts the counter).
- Existing route-level counter tests (`test_models_route.py`, `test_chat_route.py`) stay unchanged
  and green — they now exercise the `main.py` wiring.
- Full suite green.

**Commit:** `refactor(bff): inject metrics hook and request id into ParasailClient`.

---

### Task 2: One `_send` for every Parasail call

**Problem.** `get_models` and `open_chat_stream` each repeat: send; on `httpx.TransportError` report
`TRANSPORT_ERROR_STATUS` and raise `transport_error()`; report the status; on non-2xx normalize the
body into an `ApiError`. The two copies differ only in streaming and in how the error body is read.

**Target design** (all in `bff/app/parasail/client.py`):

```python
async def _send(self, endpoint: str, request: httpx.Request, *, stream: bool) -> httpx.Response:
    """Send one request; report its result; return a 2xx response or raise a normalized ApiError.

    Non-2xx responses are read (a transport error while reading → transport_error()), closed and
    raised via normalize_upstream_error. A streamed 2xx response is returned open; the caller owns it.
    """
```

- Order inside `_send` is exactly today's: send → (TransportError: `on_result(endpoint,
  TRANSPORT_ERROR_STATUS)`, raise `transport_error()`) → `on_result(endpoint, str(status))` → if
  success return → else `aread()` (TransportError → `transport_error()`, no second `on_result`) with
  `aclose()` in `finally` → raise `normalize_upstream_error(status, content)`.
- `get_models` builds a GET request (`self._client.build_request("GET", MODELS_PATH, headers=…,
  params=…)`), calls `_send(ENDPOINT_MODELS, request, stream=False)`, then keeps its existing JSON /
  shape validation (`unexpected_models_body`).
- `open_chat_stream` builds its POST request as today and returns
  `ChatStream(await self._send(ENDPOINT_CHAT, request, stream=True))`.

**Tests** (in `tests/test_parasail_client.py`):
- A streamed chat call whose non-2xx error body fails mid-read (`httpx.Response(500, stream=<async
  iterator raising httpx.ReadError>)`) raises `ApiError` of type `upstream_unreachable` and reports
  `("chat", "500")` exactly once.
- `get_models` non-2xx with a JSON error body still maps as before (e.g. 404 `model_not_found` body →
  `model_not_found`), and reports once.
- All existing tests stay green unchanged.

**Commit:** `refactor(bff): one _send for every Parasail call`.
