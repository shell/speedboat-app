# BFF error boundaries — Implementation Plan

**Goal:** Address review findings 1b (every `parasail/` module transitively imports FastAPI/Starlette
through `app/errors.py`), 3f (the error → JSON response conversion is written twice) and 3d (error
`type` strings are scattered literals across modules although they are the public contract the web
app's `web/src/lib/errorCopy.ts` branches on). Pure internal refactor.

**Spec:** this plan (derived from the bff/app re-review; no separate spec document).

## Global Constraints

- Working dir: `speedboat-app/` (git repo, branch `feat/playground`). Run tests with
  `cd bff && .venv/bin/pytest -q` (baseline 148 passing). All existing behaviour must stay green;
  adapt tests only where an import path moved, never weaken an assertion.
- Externally observable behaviour is frozen: the error envelope
  `{"error": {type, code, message, request_id, retryable}}` (same `type` strings, status codes,
  messages and `retryable` values for every path), SSE bytes, HTTP status codes, `X-Request-ID`
  header, metric names/labels, log event names and fields (`http.unhandled_exception` with exc_info).
- Never log or put prompt/response text, the API key or Authorization values in logs or metric labels.
- Python 3.12, stdlib + existing deps only. No new deps.
- Imports: stdlib, third-party, local groups, each sorted.
- Commit messages: conventional style `refactor(bff): …`, each carrying the Co-Authored-By trailer its committing agent's harness assigns. Do not push.

---

### Task 1: Framework-free `errors.py`; web error handling moves to `error_handlers.py`

**Problem.** `bff/app/errors.py` holds both the domain error (`ApiError`, `error_body`) and the
FastAPI/ASGI layer (`install_error_handlers`, `ErrorBoundaryMiddleware`, `validation_message`) and
imports `fastapi`, `starlette`, `obs.logging`, `obs.request_id`. `parasail/errors.py`,
`parasail/catalog.py`, `parasail/stream.py` and `chat/stream.py` import `ApiError` from it, so
importing the Parasail package drags in FastAPI, Starlette and Pydantic.

**Target design.**
- `bff/app/errors.py` keeps only `ApiError` and `error_body`, with no imports from `fastapi`,
  `starlette`, `pydantic` or any `app.*` module. Module docstring: the error type every layer raises
  and its wire shape.
- New `bff/app/error_handlers.py` (the web layer) receives, unchanged in behaviour:
  `validation_message`, `install_error_handlers`, `ErrorBoundaryMiddleware` (with its docstring).
  It imports `ApiError`/`error_body` from `.errors`.
- `bff/app/main.py` imports `ErrorBoundaryMiddleware, install_error_handlers` from
  `.error_handlers`. No other importer changes (they only use `ApiError`/`error_body`).

**Tests.**
- `tests/test_errors.py`: import `validation_message` from `app.error_handlers`; everything else
  unchanged.
- New boundary guard (in `tests/test_errors.py`): for each of `app.errors`, `app.parasail`,
  `app.chat.stream`, run `sys.executable -c "import sys, <mod>; ..."` in a subprocess (cwd = the
  `bff/` directory) and assert none of `fastapi`, `starlette`, `pydantic` appear in `sys.modules`
  (top-level package names). Parametrize over the three modules. Today all three fail this check
  (RED); after the split all three pass.
- Full suite green.

**Commit:** `refactor(bff): framework-free errors module; web error handling in error_handlers`.

---

### Task 2: One `error_response()` for every error answer

**Problem.** `install_error_handlers` builds `JSONResponse(error_body(err, request_id_var.get()),
status_code=err.status)` in its local `respond()`, and `ErrorBoundaryMiddleware` builds the same
response inline with `status_code=500`.

**Target design** (all in `bff/app/error_handlers.py`):
- Module-level `def error_response(err: ApiError) -> JSONResponse:` returning
  `JSONResponse(error_body(err, request_id_var.get()), status_code=err.status)`.
- The three exception handlers return `error_response(...)`; the local `respond()` is removed.
- `ErrorBoundaryMiddleware` sends `await error_response(err)(scope, receive, send)` where `err` is
  its 500 `internal_error` `ApiError` (status therefore comes from `err.status`, still 500).

**Tests.**
- Unit test for `error_response`: with `request_id_var` set to a known id (reset via the token
  afterwards), the response has `status_code == err.status` and its JSON body equals
  `error_body(err, <that id>)`.
- Existing handler and boundary tests (`test_errors.py`, `test_observability_http.py`) stay green
  unchanged.

**Commit:** `refactor(bff): one error_response for handlers and the error boundary`.

---

### Task 3: `ErrorType` — one vocabulary for the public error types

**Problem.** Error `type` strings are literals in `error_handlers.py` (`invalid_request`,
`not_found`, `internal_error`), `parasail/errors.py` (`upstream_unauthorized`, `model_not_found`,
`not_found`, `rate_limited`, `upstream_unavailable` ×2, `invalid_request`, `upstream_unreachable`)
and `chat/stream.py` (`upstream_dropped`). They are the API contract the web client maps to copy
(`web/src/lib/errorCopy.ts`), yet nothing names the full set.

**Target design.**
- In `bff/app/errors.py`:

  ```python
  class ErrorType(StrEnum):
      """Public `error.type` values. Clients branch on these (web/src/lib/errorCopy.ts),
      so adding, renaming or removing one is an API change."""

      INVALID_REQUEST = "invalid_request"
      NOT_FOUND = "not_found"
      MODEL_NOT_FOUND = "model_not_found"
      RATE_LIMITED = "rate_limited"
      UPSTREAM_UNAUTHORIZED = "upstream_unauthorized"
      UPSTREAM_UNAVAILABLE = "upstream_unavailable"
      UPSTREAM_UNREACHABLE = "upstream_unreachable"
      UPSTREAM_DROPPED = "upstream_dropped"
      INTERNAL_ERROR = "internal_error"
  ```

  `ApiError.__init__(self, type: ErrorType, status: int, message: str, retryable: bool)`.
- Every `ApiError(...)` construction in `bff/app` passes an `ErrorType` member — no string literal
  error types remain in `error_handlers.py`, `parasail/errors.py` or `chat/stream.py`.
- Unchanged on purpose: in `parasail/errors.py`, `_error_type(parsed) == "model_not_found"`
  compares against **Parasail's** error vocabulary (what upstream sent), not ours — keep it a
  literal. `chat.stream.StreamOutcome.UPSTREAM_DROPPED` is a metric-label outcome, a different
  vocabulary — keep it.
- Wire output is identical: `ErrorType` is a `StrEnum`, so `error_body` → JSON and log fields
  (`error_type`) serialize to the same strings.

**Tests.**
- Contract test in `tests/test_errors.py`: `{t.value for t in ErrorType}` equals the exact set of
  nine strings above (guards accidental renames).
- Serialization test: `json.dumps(error_body(ApiError(ErrorType.RATE_LIMITED, 429, "m", True), "rid"))`
  contains `"type": "rate_limited"`.
- Existing tests that assert on type strings stay green unchanged.
- Full suite green.

**Commit:** `refactor(bff): ErrorType names the public error vocabulary`.
