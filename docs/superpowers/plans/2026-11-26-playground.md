# Speedboat Playground Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A production-shaped Parasail model playground (streaming chat, params, stop, history, share links, compare re-runs) behind nginx and a Python BFF, with JSON logs, request IDs and Prometheus metrics/alerts.

**Architecture:** Browser → nginx (static SPA + `/api` reverse proxy, edge request ID) → FastAPI BFF (holds the `psk-` key, normalizes errors, relays SSE, emits logs + metrics on an internal port) → Parasail API (vendored mock in compose, or real). Prometheus scrapes the BFF and evaluates recording/alert rules; the "dashboard" is a pre-built multi-panel Prometheus graph URL.

**Tech Stack:** React 19 + TypeScript (Vite as compiler/dev server only, Vitest), `react-markdown`; Python 3.12, FastAPI, uvicorn, httpx, prometheus_client, pytest; nginx; Prometheus; Docker Compose.

**Spec:** `docs/superpowers/specs/2026-11-26-playground-design.md`

## Global Constraints

- Work on branch `feat/playground` (create it before Task 1); `speedboat-pub/` is read-only.
- Every commit message ends with the line `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Web runtime deps exactly: `react`, `react-dom`, `react-markdown`. Dev deps exactly: `vite`, `@vitejs/plugin-react`, `typescript`, `vitest`, `@types/react`, `@types/react-dom`. No state/query/CSS libraries.
- BFF deps exactly: `fastapi`, `uvicorn[standard]`, `httpx`, `prometheus_client`; dev: `pytest`. Pin with `==` to whatever installs. Python 3.12 (Docker `python:3.12-slim`; local venv `uv venv --python 3.12`). Async tests use anyio's pytest plugin (`@pytest.mark.anyio`), no extra plugin.
- Error envelope everywhere (BFF JSON responses and SSE error events): `{"error": {"type", "code", "message", "request_id", "retryable"}}`.
- Request ID header `X-Request-ID`, accepted iff it matches `^[A-Za-z0-9_-]{8,64}$`, otherwise replaced (BFF: `uuid4().hex`; nginx: `$request_id`).
- Never put prompt/response text, the API key, or `Authorization` values in logs or metric labels. `model` label is a known model id or `other`.
- Host ports: web `8080`, mock `3001`, Prometheus `9091`. Internal only: BFF `8000`, metrics `9464`.
- Env vars: `PARASAIL_BASE_URL`, `PARASAIL_API_KEY`, `BFF_ENABLE_FAULTS`, `PROMETHEUS_PUBLIC_URL`, `METRICS_PORT`, `LOG_LEVEL`. (`PROMETHEUS_PUBLIC_URL` replaces the spec's `DASHBOARD_URL`: the BFF builds the dashboard URL from panels defined in code.)
- Product copy: direct, calm, no emojis (voice from `speedboat-pub/docs/tracks/mid-junior/BRAND.md`).
- Commands: BFF tests `cd bff && .venv/bin/pytest -q`; web tests `cd web && pnpm test`; web typecheck `cd web && pnpm typecheck`.

## Review Focus

1. **SSE buffered by nginx** (tokens arrive in one burst at the end) → expected token-by-token. Pinned by `scripts/check-stream.sh` in Task 8.
2. **Stop doesn't reach upstream through nginx** (upstream keeps generating, outcome mislabeled) → expected `outcome=client_aborted` and upstream closed. Pinned by Task 5 `test_client_abort_marks_client_aborted_and_closes_upstream` + Task 8 curl `--max-time` check.
3. **Real-API shape differences**: 401 with a plain-text body, models without `pricing`/`capabilities`, base URL with a path prefix → expected clean errors, all models selectable, cost shown as "—". Pinned by Task 2 text-body case, Task 4 `test_base_url_path_prefix_preserved`, Task 11 missing-field tests.
4. **Reload mid-stream / corrupted or full localStorage** → expected: streaming variants reload as `stopped`, garbage storage falls back to a fresh state, quota errors don't crash. Pinned by Task 10 persist tests incl. `safeWrite`.
5. **Mangled or newer-version share links** (Slack truncation, `v: 2`) → expected: "invalid link" banner, no crash, no import. Pinned by Task 14 decode tests.

---

### Task 1: Repo scaffold + vendored mock

**Files:**
- Create: `mock/` (copy of `speedboat-pub/backend/`), `docker-compose.yml`, `.gitignore`, `.env.example`
- Modify: `mock/mock-server/routes/chat.py` (`_pick_response`)

**Interfaces:**
- Produces: compose service `mock` on host `3001`, healthcheck `GET /healthz`.

- [ ] **Step 1: Branch and copy the mock**

Run: `git switch -c feat/playground && rsync -a --exclude __pycache__ --exclude .DS_Store ../speedboat-pub/backend/ mock/`
Expected: `mock/Dockerfile`, `mock/mock-server/main.py` exist.

- [ ] **Step 2: Make the canned reply depend on the system prompt**

Replace the body of `_pick_response` in `mock/mock-server/routes/chat.py` (exact; spec finding 5):

```python
def _pick_response(messages: list[ChatMessage]) -> str:
    # SPEEDBOAT-APP CHANGE: include the system prompt so "edit system prompt + re-run"
    # can produce a different reply in the Compare view. Upstream mock hashes only
    # the last user message.
    last_user = next((m.content for m in reversed(messages) if m.role == "user"), "")
    system = next((m.content for m in messages if m.role == "system"), "")
    idx = sum(ord(c) for c in last_user + system) % len(CANNED_RESPONSES)
    return CANNED_RESPONSES[idx]
```

- [ ] **Step 3: Write `docker-compose.yml` with the `mock` service**

Build `./mock`, `ports: ["3001:3001"]`, `MOCK_LATENCY_MIN_MS`/`MAX_MS` env with defaults 50/300, healthcheck copied from `speedboat-pub/docker-compose.yml`, no volume.

- [ ] **Step 4: Write `.gitignore` and `.env.example`**

`.gitignore`: `.env`, `node_modules/`, `dist/`, `.venv/`, `__pycache__/`, `.pytest_cache/`, `.DS_Store`.
`.env.example` documents (commented) every env var from Global Constraints with compose defaults: `PARASAIL_BASE_URL=http://mock:3001`, `PARASAIL_API_KEY=psk-mock-mockkey`, `BFF_ENABLE_FAULTS=true`, `PROMETHEUS_PUBLIC_URL=http://localhost:9091`, plus a "Real API" block (`https://api.parasail.io/api/v1/openai`, set `BFF_ENABLE_FAULTS=false`).

- [ ] **Step 5: Verify**

Run: `docker compose up -d --build mock`, then two non-streaming `curl -s -X POST localhost:3001/v1/chat/completions -H 'Authorization: Bearer psk-mock-mockkey' -H 'Content-Type: application/json'` calls with the same user message and system prompts `"Be concise."` vs `"Use bullets."`.
Expected: different `choices[0].message.content` (if equal, the char sums collide mod 4 — tweak one system prompt and note the pair that works for the README demo).

- [ ] **Step 6: Commit** — `chore: scaffold repo with vendored mock`

---

### Task 2: BFF foundation — settings, request ID, error envelope

**Files:**
- Create: `bff/requirements.txt`, `bff/requirements-dev.txt`, `bff/pytest.ini` (`[pytest]\npythonpath = .`), `bff/app/__init__.py`, `bff/app/settings.py`, `bff/app/request_id.py`, `bff/app/errors.py`, `bff/app/main.py`
- Test: `bff/tests/test_settings.py`, `bff/tests/test_request_id.py`, `bff/tests/test_errors.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) Settings(parasail_base_url: str, parasail_api_key: str, faults_enabled: bool, prometheus_public_url: str | None, metrics_port: int | None, log_level: str)`; `Settings.from_env(env: Mapping[str, str]) -> Settings`
  - `REQUEST_ID_HEADER = "X-Request-ID"`; `request_id_var: ContextVar[str | None]`; `resolve_request_id(header: str | None) -> str`
  - `class ApiError(Exception)(type: str, status: int, message: str, retryable: bool)`; `error_body(err: ApiError, request_id: str | None) -> dict`; `normalize_upstream_error(status: int, body: bytes) -> ApiError`; `transport_error() -> ApiError`; `install_error_handlers(app: FastAPI) -> None` (handles `ApiError`, Starlette `HTTPException` → type `not_found` for 404 else `invalid_request`, `RequestValidationError` → 400 `invalid_request`, unhandled `Exception` → 500 `internal_error` logged with traceback)
  - `create_app(settings: Settings) -> FastAPI` with `GET /healthz` → `{"status": "ok"}`; `create_app_from_env() -> FastAPI` (for `uvicorn --factory`)

- [ ] **Step 1: Create venv and dependency files**

Run: `cd bff && uv venv --python 3.12 && uv pip install fastapi 'uvicorn[standard]' httpx prometheus_client pytest`, then write the installed versions (`uv pip freeze`) as `==` pins into `requirements.txt` (runtime four) and `requirements-dev.txt` (`-r requirements.txt` + pytest).

- [ ] **Step 2: Write failing tests**

```python
# test_settings.py
def test_defaults():
    s = Settings.from_env({})
    assert (s.parasail_base_url, s.parasail_api_key) == ("http://localhost:3001", "psk-mock-mockkey")
    assert s.faults_enabled is False and s.prometheus_public_url is None
    assert s.metrics_port == 9464 and s.log_level == "INFO"

@pytest.mark.parametrize("raw,expected", [("true", True), ("1", True), ("false", False), ("", False)])
def test_faults_flag(raw, expected): assert Settings.from_env({"BFF_ENABLE_FAULTS": raw}).faults_enabled is expected

def test_metrics_port_zero_disables(): assert Settings.from_env({"METRICS_PORT": "0"}).metrics_port is None

# test_request_id.py
def test_valid_id_kept(): assert resolve_request_id("abcDEF_12-3") == "abcDEF_12-3"
@pytest.mark.parametrize("bad", [None, "", "short", "has space!x", "x" * 65])
def test_invalid_id_replaced(bad):
    rid = resolve_request_id(bad)
    assert re.fullmatch(r"[0-9a-f]{32}", rid)

# test_errors.py
@pytest.mark.parametrize("status,body,type_,code,retryable", [
    (400, b'{"detail":{"error":{"type":"invalid_argument","message":"bad thing"}}}', "invalid_request", 400, False),
    (422, b'{"detail":[{"msg":"Field required"}]}', "invalid_request", 400, False),
    (401, b'{"error":{"type":"unauthorized","code":401,"message":"x"}}', "upstream_unauthorized", 502, False),
    (401, b"Unauthorized", "upstream_unauthorized", 502, False),  # real API: short text body
    (403, b"", "upstream_unauthorized", 502, False),
    (404, b'{"detail":{"error":{"type":"model_not_found","message":"Model \'x\' was not found."}}}', "model_not_found", 404, False),
    (404, b'{"error":{"type":"simulated_error","code":404,"message":"s"}}', "not_found", 404, False),
    (429, b'{"error":{"type":"simulated_error","code":429,"message":"s"}}', "rate_limited", 429, True),
    (500, b'{"error":{}}', "upstream_unavailable", 502, True),
    (503, b"<html>", "upstream_unavailable", 503, True),
])
def test_normalize(status, body, type_, code, retryable):
    e = normalize_upstream_error(status, body)
    assert (e.type, e.status, e.retryable) == (type_, code, retryable)

def test_invalid_request_keeps_upstream_message():
    assert "bad thing" in normalize_upstream_error(400, b'{"detail":{"error":{"message":"bad thing"}}}').message
    assert "Field required" in normalize_upstream_error(422, b'{"detail":[{"msg":"Field required"}]}').message

def test_unauthorized_does_not_echo_upstream():
    assert normalize_upstream_error(401, b"secret detail").message == "Upstream rejected the server's API key."

def test_error_body_shape():
    body = error_body(ApiError("rate_limited", 429, "m", True), "rid12345")
    assert body == {"error": {"type": "rate_limited", "code": 429, "message": "m", "request_id": "rid12345", "retryable": True}}

def test_transport_error(): assert (transport_error().type, transport_error().status, transport_error().retryable) == ("upstream_unreachable", 504, True)

def test_unknown_route_uses_envelope():
    r = TestClient(create_app(Settings.from_env({"METRICS_PORT": "0"}))).get("/nope")
    assert r.status_code == 404 and r.json()["error"]["type"] == "not_found"
```

- [ ] **Step 3: Run tests — expect FAIL (import errors)**

Run: `cd bff && .venv/bin/pytest -q` → FAIL.

- [ ] **Step 4: Implement `settings.py`, `request_id.py`, `errors.py`, `main.py` per Interfaces**

Messages: 5xx → `f"Upstream returned {status}."`; 429 → `"Rate limited by upstream."`; invalid_request/model_not_found use the first message found in `error.message`, `detail.error.message`, `detail[0].msg`, else the text body truncated to 200 chars; transport → `"Could not reach upstream."`. `error_body` request_id comes from `request_id_var` in the handlers.

- [ ] **Step 5: Run tests — expect PASS**

- [ ] **Step 6: Commit** — `feat(bff): settings, request IDs and normalized error envelope`

---

### Task 3: Observability foundation — JSON logs, metrics registry, HTTP middleware

**Files:**
- Create: `bff/app/obs/__init__.py`, `bff/app/obs/logging.py`, `bff/app/obs/metrics.py`, `bff/app/obs/middleware.py`
- Modify: `bff/app/main.py`
- Test: `bff/tests/test_observability_http.py`

**Interfaces:**
- Consumes: `request_id_var`, `resolve_request_id`, `REQUEST_ID_HEADER` (Task 2).
- Produces:
  - `configure_logging(level: str) -> None` — idempotent: adds (or replaces) only its own root handler (marked `_bff_json = True`) with `JsonFormatter`, never removes other root handlers (keeps pytest `caplog` working); strips handlers from `uvicorn`, `uvicorn.error`, `uvicorn.access` and sets `propagate=True`.
  - `class JsonFormatter(logging.Formatter)` → one JSON object per line: `ts` (ISO-8601 UTC), `level`, `event` (record message), `request_id`, plus `record.fields`.
  - `log_event(event: str, level: int = logging.INFO, **fields) -> None` (logger `"bff"`, fields via `extra={"fields": fields}`).
  - `class Metrics(registry: CollectorRegistry)` with attributes: `http_requests` Counter `bff_http_requests_total{route,method,status}`; `http_duration` Histogram `bff_http_request_duration_seconds{route}`; `upstream_requests` Counter `upstream_requests_total{endpoint,status}`; `llm_ttft` Histogram `llm_ttft_seconds{model}` buckets `(0.05,0.1,0.2,0.3,0.5,0.75,1,1.5,2,3,5,10)`; `llm_stream_duration` Histogram `llm_stream_duration_seconds{model}` buckets `(0.5,1,2,3,5,10,20,30,60,120)`; `llm_stream_outcomes` Counter `llm_stream_outcomes_total{model,outcome}`; `llm_tokens` Counter `llm_tokens_total{model,kind}`; `llm_cost` Counter `llm_cost_usd_total{model}`; `llm_active_streams` Gauge; `.registry`.
  - `route_label(path: str) -> str` — path if in `{"/api/models", "/api/chat/completions", "/api/config", "/healthz"}`, else `"other"`.
  - `class ObservabilityMiddleware` (pure ASGI, not `BaseHTTPMiddleware`, so streaming/disconnects pass through): resolves + sets `request_id_var`, adds `X-Request-ID` to `http.response.start`, and in `finally` records `http_requests`/`http_duration` and logs `http.request` with `method, path, route, status, duration_ms` (status 500 if the response never started).
  - `create_app(settings, *, registry: CollectorRegistry | None = None)`; `app.state.metrics: Metrics`; lifespan starts `prometheus_client.start_http_server(settings.metrics_port, registry=...)` when `metrics_port` is set and shuts it down on exit.

- [ ] **Step 1: Write failing tests** — module fixtures: `registry` = fresh `CollectorRegistry()`; `client` = `with TestClient(create_app(Settings.from_env({"METRICS_PORT": "0"}), registry=registry)) as c: yield c`

```python
def test_echoes_valid_request_id(client): assert client.get("/healthz", headers={"X-Request-ID": "abcdefgh1234"}).headers["X-Request-ID"] == "abcdefgh1234"
def test_generates_request_id(client): assert re.fullmatch(r"[0-9a-f]{32}", client.get("/healthz").headers["X-Request-ID"])

def test_access_log_record(client, caplog):
    client.get("/healthz", headers={"X-Request-ID": "abcdefgh1234"})
    rec = next(r for r in caplog.records if r.getMessage() == "http.request")
    assert rec.fields["route"] == "/healthz" and rec.fields["status"] == 200 and rec.fields["method"] == "GET"
    assert json.loads(JsonFormatter().format(rec))["request_id"] == "abcdefgh1234"

def test_http_metrics(client, registry):
    client.get("/healthz"); client.get("/healthz"); client.get("/nope")
    assert registry.get_sample_value("bff_http_requests_total", {"route": "/healthz", "method": "GET", "status": "200"}) == 2
    assert registry.get_sample_value("bff_http_requests_total", {"route": "other", "method": "GET", "status": "404"}) == 1

def test_authorization_never_logged(client, caplog):
    client.get("/healthz", headers={"Authorization": "Bearer secret-token-xyz"})
    assert all("secret-token-xyz" not in JsonFormatter().format(r) for r in caplog.records)
```

- [ ] **Step 2: Run — expect FAIL**
- [ ] **Step 3: Implement per Interfaces**
- [ ] **Step 4: Run — expect PASS** (all Task 2 tests still pass)
- [ ] **Step 5: Commit** — `feat(bff): JSON logging, request-scoped IDs and HTTP metrics`

---

### Task 4: Upstream client, model catalog, `GET /api/models`

**Files:**
- Create: `bff/app/upstream.py`, `bff/app/catalog.py`, `bff/app/routes/__init__.py`, `bff/app/routes/models.py`, `bff/tests/conftest.py`
- Modify: `bff/app/main.py`
- Test: `bff/tests/test_models_route.py`, `bff/tests/test_catalog.py`

**Interfaces:**
- Consumes: `Metrics`, `ApiError`, `normalize_upstream_error`, `transport_error`, `request_id_var`.
- Produces:
  - `class UpstreamClient(client: httpx.AsyncClient, api_key: str, metrics: Metrics)`; `async get_models(*, simulate: int | None = None) -> dict`. Every call sends `Authorization: Bearer <api_key>`, `X-Request-ID: <request_id_var>`, query `_simulate=<n>` when set; records `upstream_requests{endpoint="models", status=<code> | "error"}`.
  - `@dataclass(frozen=True) Pricing(input_per_mtok_usd: float, output_per_mtok_usd: float)`
  - `class ModelCatalog(upstream: UpstreamClient, ttl_s: float = 300, clock: Callable[[], float] = time.monotonic)`: `update(models: list[dict]) -> None`; `async ensure_loaded() -> None` (refresh if older than TTL; on `ApiError` log `catalog.refresh_failed` and keep the old data); `label_for(model: str) -> str` (`"other"` if unknown); `pricing_for(model: str) -> Pricing | None`.
  - `create_app(settings, *, registry=None, transport: httpx.AsyncBaseTransport | None = None)` builds `httpx.AsyncClient(base_url=settings.parasail_base_url, transport=transport, timeout=httpx.Timeout(connect=5, read=30, write=10, pool=5))`, closes it on shutdown; `app.state.upstream`, `app.state.catalog`.
  - `GET /api/models` → upstream JSON unchanged; calls `catalog.update(body["data"])`.
  - Test fixture: `make_client(handler: Callable[[httpx.Request], httpx.Response], **settings_overrides) -> tuple[TestClient, CollectorRegistry]` using `httpx.MockTransport(handler)`; base settings: base URL `http://upstream.test`, key `psk-test-secret`, faults off, `metrics_port=None`. Shared constants `MODEL_70B` (seed-data entry with pricing 0.40/0.80).

- [ ] **Step 1: Write failing tests**

```python
def test_models_passthrough():  # 200, body == {"object": "list", "data": [MODEL_70B]}
def test_injects_server_key_and_drops_client_auth():
    # client sends Authorization: Bearer psk-evil-x; handler records request
    assert seen.headers["authorization"] == "Bearer psk-test-secret"
def test_forwards_request_id_upstream():  # X-Request-ID "req12345abc" reaches handler unchanged
def test_base_url_path_prefix_preserved():
    # make_client(..., parasail_base_url="http://upstream.test/api/v1/openai")
    assert seen.url.path == "/api/v1/openai/v1/models"
def test_upstream_429_normalized():
    r = client.get("/api/models")
    assert r.status_code == 429 and r.json()["error"]["type"] == "rate_limited" and r.json()["error"]["retryable"] is True
    assert r.json()["error"]["request_id"] == r.headers["X-Request-ID"]
def test_connect_error_is_504():  # handler raises httpx.ConnectError → 504 upstream_unreachable
def test_upstream_metric():
    assert registry.get_sample_value("upstream_requests_total", {"endpoint": "models", "status": "429"}) == 1
    # ConnectError case → status "error"

# test_catalog.py
def test_label_for_known_and_unknown():  # "parasail-llama-3.1-70b-instruct" → itself; "x" → "other"
def test_pricing_missing_is_none():       # model dict without "pricing" → pricing_for(...) is None
async def test_ensure_loaded_caches_within_ttl():   # two calls → handler called once
async def test_ensure_loaded_refreshes_after_ttl():  # fake clock advanced 301s → called twice
async def test_refresh_failure_keeps_running():      # handler 503 → no raise; label_for(...) == "other"
```

- [ ] **Step 2: Run — expect FAIL**
- [ ] **Step 3: Implement per Interfaces** (`httpx.TransportError` → `transport_error()`; non-2xx → `normalize_upstream_error(status, await resp.aread())`)
- [ ] **Step 4: Run — expect PASS**
- [ ] **Step 5: Commit** — `feat(bff): upstream client, model catalog and /api/models`

---

### Task 5: Chat streaming proxy

**Files:**
- Create: `bff/app/sse.py`, `bff/app/chat_stream.py`, `bff/app/routes/chat.py`
- Modify: `bff/app/upstream.py`, `bff/app/main.py`
- Test: `bff/tests/test_sse.py`, `bff/tests/test_chat_route.py`, `bff/tests/test_chat_stream.py`

**Interfaces:**
- Consumes: `UpstreamClient`, `ModelCatalog`, `ApiError`, `error_body`, `request_id_var`.
- Produces:
  - `class SseParser`: `feed(chunk: bytes) -> list[str]` — returns the `data:` payloads of complete events; handles `\r\n`, events split across chunks, ignores `event:`/comment lines.
  - `class ChatRequest(BaseModel)` (`extra="ignore"`): `model: str` (1–200 chars); `messages: list[ChatMessage]` (1–200; `role: Literal["system","user","assistant"]`, `content: str`); `temperature: float | None` (0–2); `top_p: float | None` (>0, ≤1); `max_tokens: int | None` (1–32768); `stop: list[str] | None` (≤4); `seed: int | None`.
  - `upstream_body(req: ChatRequest) -> dict` — `model_dump(exclude_none=True)` + `"stream": True` + `"stream_options": {"include_usage": True}`.
  - `UpstreamClient.open_chat_stream(body: dict, *, simulate: int | None = None) -> httpx.Response` — `client.send(..., stream=True)`; on non-2xx reads body, closes, raises normalized `ApiError`; records `upstream_requests{endpoint="chat"}`.
  - `@dataclass StreamStats(model_label: str, started_at: float, first_token_at: float | None = None, chunks: int = 0, usage: dict | None = None, outcome: str = "upstream_dropped", error_type: str | None = None, injected: bool = False)`.
  - `sse_error_event(err: ApiError, request_id: str) -> bytes` → `b"data: " + json(error_body) + b"\n\n"`.
  - `async relay_stream(upstream: httpx.Response, stats: StreamStats, *, request_id: str, drop_after: int | None, on_finish: Callable[[StreamStats], None], clock: Callable[[], float] = time.monotonic) -> AsyncIterator[bytes]`. Re-emits each payload as `data: <payload>\n\n`. A **content chunk** = non-empty `choices[0].delta.content`; first one sets `first_token_at`; `chunks` counts them; a chunk with `usage` sets `stats.usage`. `[DONE]` → `outcome="completed"`, emit `data: [DONE]\n\n`, stop. `drop_after` reached → `outcome="upstream_dropped"`, `injected=True`, emit error event, stop. Stream ends without `[DONE]` or `httpx.TransportError` (incl. `ReadTimeout`) → `outcome="upstream_dropped"`, emit error event `ApiError("upstream_dropped", 502, "The upstream stream ended before completion.", True)`. `asyncio.CancelledError`/`GeneratorExit` → `outcome="client_aborted"`, re-raise. `finally`: `with anyio.CancelScope(shield=True): await upstream.aclose()`, then `on_finish(stats)` exactly once.
  - `POST /api/chat/completions`: validate → `await catalog.ensure_loaded()` → `open_chat_stream` (pre-stream errors return the JSON envelope with the mapped status) → `StreamingResponse(relay_stream(..., drop_after=None, on_finish=lambda s: None), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})`. (Task 6 replaces `drop_after`/`on_finish`.)

- [ ] **Step 1: Write failing tests**

```python
# test_sse.py
def test_split_chunks(): p = SseParser(); assert p.feed(b'data: {"a"') == [] and p.feed(b':1}\n\ndata: [DONE]\n\n') == ['{"a":1}', "[DONE]"]
def test_crlf(): assert SseParser().feed(b"data: x\r\n\r\n") == ["x"]
def test_ignores_event_lines(): assert SseParser().feed(b"event: log\ndata: y\n\n") == ["y"]

# test_chat_route.py  (sse_body(*payloads) helper builds the upstream body)
def test_streams_events_and_done():      # 3 content events + usage chunk + [DONE] → 200 text/event-stream, payloads identical, last "[DONE]"
def test_upstream_body_allowlisted():
    # client body adds "api_key": "x", "n": 5, "stream": False
    assert "api_key" not in sent and "n" not in sent
    assert sent["stream"] is True and sent["stream_options"] == {"include_usage": True}
def test_invalid_body_is_400_envelope():  # messages [] → 400, error.type "invalid_request"
def test_pre_stream_404_is_json():        # upstream 404 model_not_found → 404 JSON envelope, content-type application/json
def test_missing_done_emits_error_event():
    # 2 content events then EOF → last payload json: error.type "upstream_dropped", retryable True; no "[DONE]"

# test_chat_stream.py  (@pytest.mark.anyio; upstream = httpx.Response(200, content=agen()))
async def test_read_timeout_midstream_emits_error_event():  # agen yields 1 event then raises httpx.ReadTimeout → error event last; stats.outcome == "upstream_dropped"
async def test_client_abort_marks_client_aborted_and_closes_upstream():
    gen = relay_stream(...); await gen.__anext__(); await gen.aclose()
    assert stats.outcome == "client_aborted" and upstream.is_closed and finished == [stats]
async def test_drop_after_cuts_stream():  # drop_after=2, 5 content events → 2 content payloads then error event; stats.injected is True
async def test_ttft_and_usage_captured(): # fake clock; first_token_at set at first content chunk; stats.usage == {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8}; outcome "completed"
```

- [ ] **Step 2: Run — expect FAIL**
- [ ] **Step 3: Implement per Interfaces**
- [ ] **Step 4: Run — expect PASS**
- [ ] **Step 5: Smoke against the real mock**

Run: `cd bff && PARASAIL_BASE_URL=http://localhost:3001 METRICS_PORT=0 .venv/bin/uvicorn app.main:create_app_from_env --factory --port 8000` and `curl -N localhost:8000/api/chat/completions -H 'Content-Type: application/json' -d '{"model":"parasail-llama-3.1-8b-instruct","messages":[{"role":"user","content":"hi"}]}'`
Expected: incremental `data:` lines ending in `data: [DONE]`.

- [ ] **Step 6: Commit** — `feat(bff): SSE chat proxy with abort handling and mid-stream errors`

---

### Task 6: Stream telemetry + dev faults

**Files:**
- Create: `bff/app/obs/stream_telemetry.py`, `bff/app/faults.py`
- Modify: `bff/app/routes/chat.py`, `bff/app/routes/models.py`
- Test: `bff/tests/test_stream_telemetry.py`, `bff/tests/test_faults.py`

**Interfaces:**
- Consumes: `StreamStats`, `Metrics`, `ModelCatalog.pricing_for`, `log_event`.
- Produces:
  - `finish_stream(stats: StreamStats, *, metrics: Metrics, pricing: Pricing | None, now: float) -> dict` — returns and logs (`chat.stream_end`) `{model, outcome, ttft_ms, duration_ms, chunks, prompt_tokens, completion_tokens, cost_usd, error_type, injected}` (ints in ms; tokens/cost `None` when no usage; cost = `prompt*in/1e6 + completion*out/1e6`). Metrics: `llm_stream_outcomes{model,outcome}` +1; `llm_ttft` observe only if `first_token_at`; `llm_stream_duration` observe; tokens (`kind` `prompt`/`completion`) and cost only when usage present; `llm_active_streams` −1.
  - Route increments `llm_active_streams` right after the upstream stream opens; `on_finish=lambda s: finish_stream(s, metrics=..., pricing=catalog.pricing_for(model), now=time.monotonic())`.
  - `@dataclass(frozen=True) Faults(simulate: int | None, drop_after: int | None)`; `parse_faults(headers: Mapping[str, str], enabled: bool) -> Faults` — headers `X-Debug-Simulate` (int 400–599 else `None`) and `X-Debug-Drop-After` (int ≥ 0 else `None`); all `None` when disabled. Both routes pass `simulate`; chat passes `drop_after`.

- [ ] **Step 1: Write failing tests**

```python
def test_stream_end_summary():
    s = StreamStats("parasail-llama-3.1-70b-instruct", started_at=10.0, first_token_at=10.2, chunks=7,
                    usage={"prompt_tokens": 10, "completion_tokens": 20}, outcome="completed")
    out = finish_stream(s, metrics=m, pricing=Pricing(0.40, 0.80), now=11.0)
    assert out["ttft_ms"] == 200 and out["duration_ms"] == 1000 and out["cost_usd"] == pytest.approx(2e-5)
    assert out["prompt_tokens"] == 10 and out["completion_tokens"] == 20 and out["injected"] is False
def test_completed_stream_metrics():  # outcomes{completed}==1, llm_ttft_seconds_count==1, tokens prompt==10/completion==20, cost==2e-5
def test_aborted_without_token():     # first_token_at None, outcome client_aborted → llm_ttft_seconds_count 0, outcomes{client_aborted}==1, ttft_ms None
def test_active_streams_returns_to_zero():  # full route request → llm_active_streams == 0 afterwards
def test_no_prompt_text_or_key_in_logs(caplog):  # route request with content "SECRET-PROMPT-123" → neither it nor "psk-test-secret" in any formatted record
def test_faults_ignored_when_disabled(): assert parse_faults({"X-Debug-Simulate": "503"}, enabled=False) == Faults(None, None)
@pytest.mark.parametrize("raw,expected", [("503", 503), ("200", None), ("abc", None)])
def test_simulate_parsing(raw, expected): assert parse_faults({"X-Debug-Simulate": raw}, enabled=True).simulate == expected
def test_simulate_forwarded_as_query():  # faults on, X-Debug-Simulate 503 on /api/chat/completions → upstream url has _simulate=503
def test_drop_after_route_level(caplog):  # X-Debug-Drop-After 1 → one content payload then error event; chat.stream_end has injected True
```

- [ ] **Step 2: Run — expect FAIL**
- [ ] **Step 3: Implement per Interfaces**
- [ ] **Step 4: Run — expect PASS**
- [ ] **Step 5: Commit** — `feat(bff): per-stream telemetry and dev fault injection`

---

### Task 7: Prometheus config, dashboard URL, `/api/config`, BFF container

**Files:**
- Create: `bff/app/dashboard.py`, `bff/app/routes/meta.py`, `bff/Dockerfile`, `bff/.dockerignore`, `ops/prometheus/prometheus.yml`, `ops/prometheus/rules.yml`
- Modify: `bff/app/main.py`, `docker-compose.yml`
- Test: `bff/tests/test_dashboard.py`, `bff/tests/test_config_route.py`

**Interfaces:**
- Produces:
  - `PANELS: list[tuple[str, str]]` (title, PromQL), exactly:
    1. `Chat requests/s by status` — `sum by (status) (rate(bff_http_requests_total{route="/api/chat/completions"}[1m]))`
    2. `Upstream error ratio` — `job:upstream_error_ratio:rate5m`
    3. `TTFT p50 / p95 (s)` — `{__name__=~"model:llm_ttft_seconds:p(50|95)_5m"}`
    4. `Stream outcomes/s` — `sum by (outcome) (rate(llm_stream_outcomes_total[5m]))`
    5. `Active streams` — `llm_active_streams`
    6. `Spend USD/min` — `sum(rate(llm_cost_usd_total[5m])) * 60`
  - `build_dashboard_url(base_url: str, panels: list[tuple[str, str]] = PANELS, range_input: str = "15m") -> str` → `f"{base}/graph?" + urlencode` of `g{i}.expr`, `g{i}.tab=0`, `g{i}.range_input`; `python -m app.dashboard` prints it for `PROMETHEUS_PUBLIC_URL` (default `http://localhost:9091`).
  - `GET /api/config` → `{"faults_enabled": bool, "dashboard_url": str | None}` (`None` when `PROMETHEUS_PUBLIC_URL` unset).
  - `rules.yml` recording rules: `job:bff_http_requests:rate1m`, `job:upstream_error_ratio:rate5m` (`status=~"5..|429|error"` over all), `model:llm_ttft_seconds:p50_5m`, `model:llm_ttft_seconds:p95_5m` (`histogram_quantile` over `sum by (le, model)`). Alerts: `UpstreamErrorRateHigh` (`job:upstream_error_ratio:rate5m > 0.05`, for 2m, severity page), `TTFTp95High` (`model:llm_ttft_seconds:p95_5m > 2`, for 5m, ticket), `StreamDropRateHigh` (dropped+upstream_error share of outcomes > 0.05, for 2m, page), `UpstreamUnauthorized` (`increase(upstream_requests_total{status=~"401|403"}[5m]) > 0`, for 0m, page). Each alert has a one-line `summary` annotation saying what to check first.

- [ ] **Step 1: Write failing tests**

```python
def test_dashboard_url_panels():
    url = build_dashboard_url("http://localhost:9091")
    assert url.startswith("http://localhost:9091/graph?")
    q = parse_qs(urlparse(url).query)
    assert [q[f"g{i}.expr"][0] for i in range(6)] == [expr for _, expr in PANELS]
    assert all(q[f"g{i}.tab"] == ["0"] and q[f"g{i}.range_input"] == ["15m"] for i in range(6))
def test_config_with_dashboard():  # PROMETHEUS_PUBLIC_URL set, faults on → {"faults_enabled": True, "dashboard_url": build_dashboard_url(...)}
def test_config_without_dashboard():  # → dashboard_url None
```

- [ ] **Step 2: Run — expect FAIL** · **Step 3: Implement** · **Step 4: Run — expect PASS**

- [ ] **Step 5: Container + Prometheus wiring**

`bff/Dockerfile`: `python:3.12-slim`, install `requirements.txt`, copy `app/`, `CMD ["uvicorn", "app.main:create_app_from_env", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]`. `prometheus.yml`: `scrape_interval: 5s`, `evaluation_interval: 5s`, `rule_files: [rules.yml]`, job `bff` → `app:9464`. Compose: `app` (build `./bff`, env defaults from `.env.example`, `METRICS_PORT=9464`, no published ports, `depends_on: mock: service_healthy`, healthcheck `/healthz`); `prometheus` (pin the newest `prom/prometheus:v3.*` tag that `docker pull` confirms, `9091:9090`, mount `./ops/prometheus:/etc/prometheus:ro`).

- [ ] **Step 6: Verify**

Run: `docker run --rm -v "$PWD/ops/prometheus:/etc/prometheus" --entrypoint promtool <pinned image> check config /etc/prometheus/prometheus.yml` → `SUCCESS` for config and rules.
Run: `docker compose up -d --build mock app prometheus`; after 10s `curl -s localhost:9091/api/v1/targets | grep -o '"health":"up"'` → one match; `curl -s localhost:9091/api/v1/rules | grep -o '"type":"alerting"' | wc -l` → 4.
Open the URL from `docker compose exec app python -m app.dashboard` in a browser → 6 graph panels. If the pinned Prometheus ignores `g{i}.tab=0`, switch the value to `graph`, update the test, re-run.

- [ ] **Step 7: Commit** — `feat(ops): prometheus scrape, alert rules, dashboard link and app container`

---

### Task 8: Web scaffold + nginx edge — streaming and abort through nginx

**Files:**
- Create: `web/package.json`, `web/pnpm-lock.yaml`, `web/tsconfig.json`, `web/vite.config.ts`, `web/index.html`, `web/src/main.tsx`, `web/src/App.tsx`, `web/nginx.conf`, `web/Dockerfile`, `web/.dockerignore`, `scripts/check-stream.sh`
- Modify: `docker-compose.yml`

**Interfaces:**
- Produces: scripts `dev` (`vite`), `build` (`tsc --noEmit && vite build`), `test` (`vitest run`), `typecheck` (`tsc --noEmit`); Vite dev proxy `/api → http://localhost:8000`; Vitest `environment: "node"`; compose `web` on `8080:80`.
- `App.tsx` at this stage renders the app title only (replaced in Task 12).

- [ ] **Step 1: Scaffold**

Hand-write `package.json` (deps per Global Constraints, `"type": "module"`), then `pnpm install`. Strict `tsconfig.json` (`"jsx": "react-jsx"`, `"moduleResolution": "bundler"`, `"noEmit": true`).

- [ ] **Step 2: Write `nginx.conf`**

- `map $http_x_request_id $req_id { "~^[A-Za-z0-9_-]{8,64}$" $http_x_request_id; default $request_id; }`
- `log_format json escape=json` with `ts`, `request_id` ($req_id), `method`, `uri`, `status`, `request_time`, `upstream_response_time`, `body_bytes_sent`; `access_log /dev/stdout json`.
- `client_max_body_size 1m`.
- `location /api/`: `proxy_pass http://app:8000`, `proxy_http_version 1.1`, `proxy_set_header Connection ""`, `proxy_set_header X-Request-ID $req_id`, `proxy_set_header Host $host`, `proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for`, `proxy_buffering off`, `proxy_cache off`, `proxy_read_timeout 300s`.
- `location /assets/`: `expires 1y; add_header Cache-Control "public, immutable"`. `location = /index.html`: `add_header Cache-Control "no-cache"`. `location /`: `try_files $uri /index.html`.

- [ ] **Step 3: `web/Dockerfile`** — stage 1 `node:24-alpine`, `corepack enable`, `pnpm install --frozen-lockfile`, `pnpm build`; stage 2 `nginx:1.27-alpine` with `dist/` → `/usr/share/nginx/html` and `nginx.conf` → `/etc/nginx/conf.d/default.conf`. Add `web` to compose (`depends_on: app`).

- [ ] **Step 4: `scripts/check-stream.sh`** — streams one chat through `http://localhost:8080/api/chat/completions` and prints `curl -w` `time_starttransfer` and `time_total`; exits non-zero unless `time_starttransfer < 0.6` and `time_total > 1.0`.

- [ ] **Step 5: Verify**

Run: `docker compose up -d --build && ./scripts/check-stream.sh` → exit 0 (Review Focus 1).
Run: `curl -sN --max-time 0.5 -H 'X-Request-ID: abort-check-0001' localhost:8080/api/chat/completions -H 'Content-Type: application/json' -d '{"model":"parasail-llama-3.1-8b-instruct","messages":[{"role":"user","content":"hi"}]}'; sleep 1; docker compose logs app | grep abort-check-0001 | grep chat.stream_end` → `"outcome": "client_aborted"` (Review Focus 2).
Run: `docker compose logs web app | grep -c abort-check-0001` → ≥ 3 (nginx line + app access line + stream_end).
Run: `curl -s localhost:8080/metrics | grep -c bff_http` → 0.

- [ ] **Step 6: Commit** — `feat(web): scaffold and nginx edge with SSE-safe proxying`

---

### Task 9: Web API client + SSE parser

**Files:**
- Create: `web/src/lib/sse.ts`, `web/src/lib/api.ts`
- Test: `web/src/lib/sse.test.ts`, `web/src/lib/api.test.ts`

**Interfaces:**
- Produces:
  - `type SseEvent = { event: string | null; data: string }`; `createSseParser(): { feed(text: string): SseEvent[] }` (handles `\r\n` and split chunks).
  - `type ApiErrorShape = { type: string; code: number; message: string; requestId: string; retryable: boolean }`; `class ApiError extends Error` with those fields; `toShape(e: ApiError): ApiErrorShape`.
  - `type Pricing = { input_per_mtok_usd: number; output_per_mtok_usd: number }`; `type Model = { id: string; context_length?: number; capabilities?: string[]; pricing?: Pricing }`.
  - `type AppConfig = { faultsEnabled: boolean; dashboardUrl: string | null }`; `type Faults = { simulate: number | null; dropAfter: number | null }`.
  - `type ChatMessage = { role: "system" | "user" | "assistant"; content: string }`; `type ChatRequestBody = { model: string; messages: ChatMessage[]; temperature: number; top_p: number; max_tokens: number; stop?: string[]; seed?: number }`; `type Usage = { prompt_tokens: number; completion_tokens: number }`.
  - `newRequestId(): string` (`crypto.randomUUID()`).
  - `fetchModels(opts?: { signal?: AbortSignal; fetchImpl?: typeof fetch }): Promise<Model[]>` (throws `ApiError`); `fetchConfig(opts?): Promise<AppConfig>` (never throws; `{faultsEnabled: false, dashboardUrl: null}` on failure).
  - `streamChat(body: ChatRequestBody, opts: { requestId: string; signal: AbortSignal; faults?: Faults; onDelta: (text: string) => void; onFirstToken?: () => void; fetchImpl?: typeof fetch }): Promise<{ outcome: "done" | "stopped"; usage: Usage | null }>` — sends `X-Request-ID`, `X-Debug-Simulate`/`X-Debug-Drop-After` when set. Non-2xx JSON envelope → `ApiError` from body; non-JSON → `ApiError("app_unreachable", status, …, retryable true)`; fetch `TypeError` → `app_unreachable` (code 0); SSE `{"error":…}` payload → `ApiError` from it; EOF without `[DONE]` → `ApiError("stream_interrupted", 0, …, retryable true)`; abort → `{outcome: "stopped"}`. `requestId` on errors = body's `request_id` ?? response header ?? `opts.requestId`.

- [ ] **Step 1: Write failing tests** (fake fetch returns `new Response(ReadableStream of encoded chunks, {status, headers})`)

```ts
test("parser joins split events", () => { const p = createSseParser(); expect(p.feed('data: {"a"')).toEqual([]); expect(p.feed(':1}\n\n')).toEqual([{ event: null, data: '{"a":1}' }]); });
test("parser handles CRLF", () => expect(createSseParser().feed("data: x\r\n\r\n")).toEqual([{ event: null, data: "x" }]));
test("streams deltas across chunk boundaries", async () => {
  // chunks: 'data: {"choices":[{"delta":{"content":"Hel', 'lo"}}]}\n\ndata: {"choices":[{"delta":{"content":" world"}}]}\n\n',
  //         'data: {"choices":[{"delta":{},"finish_reason":"stop"}],"usage":{"prompt_tokens":5,"completion_tokens":2}}\n\ndata: [DONE]\n\n'
  expect(deltas).toEqual(["Hello", " world"]);
  expect(result).toEqual({ outcome: "done", usage: { prompt_tokens: 5, completion_tokens: 2 } });
  expect(firstTokenCalls).toBe(1);
});
test("sends request id and fault headers", ...);     // X-Request-ID, X-Debug-Simulate "429", X-Debug-Drop-After "3"
test("json error envelope becomes ApiError", ...);   // 429 body → type "rate_limited", retryable true, requestId from body
test("non-json 502 is app_unreachable", ...);        // "<html>bad gateway</html>" → type "app_unreachable", retryable true
test("error event mid-stream keeps partial", ...);   // deltas ["Hi"] then rejects with type "upstream_dropped"
test("eof without DONE is stream_interrupted", ...);
test("abort resolves stopped", ...);                 // controller.abort() mid-stream → { outcome: "stopped", usage: null }
test("network failure is app_unreachable", ...);     // fetchImpl rejects TypeError → code 0
test("fetchConfig falls back on failure", ...);      // rejects → { faultsEnabled: false, dashboardUrl: null }
```

- [ ] **Step 2: Run — expect FAIL** · **Step 3: Implement** · **Step 4: Run `pnpm test` — expect PASS**
- [ ] **Step 5: Commit** — `feat(web): API client with SSE streaming and typed errors`

---

### Task 10: Playground state — reducer, message builder, persistence

**Files:**
- Create: `web/src/state/types.ts`, `web/src/state/reducer.ts`, `web/src/state/messages.ts`, `web/src/state/persist.ts`
- Test: `web/src/state/reducer.test.ts`, `web/src/state/messages.test.ts`, `web/src/state/persist.test.ts`

**Interfaces:**
- Consumes: `ApiErrorShape`, `ChatMessage` (Task 9).
- Produces:
  - `type Params = { temperature: number; top_p: number; max_tokens: number; stop: string[]; seed: number | null }`; `DEFAULT_PARAMS = { temperature: 0.7, top_p: 1, max_tokens: 512, stop: [], seed: null }`.
  - `type VariantStatus = "streaming" | "done" | "stopped" | "error"`; `type VariantMeta = { requestId: string; promptTokensEstimate: number; ttftMs: number | null; durationMs: number | null; promptTokens: number | null; completionTokens: number | null; costUsd: number | null }`.
  - `type Variant = { id: string; model: string; params: Params; systemPrompt: string; content: string; status: VariantStatus; error: ApiErrorShape | null; meta: VariantMeta; createdAt: number }`; `type Turn = { id: string; user: string; variants: Variant[]; activeIdx: number }`; `type Chat = { id: string; title: string; model: string; params: Params; systemPrompt: string; draft: string; turns: Turn[]; createdAt: number; updatedAt: number }`; `type PlaygroundState = { chats: Chat[]; activeChatId: string | null }`.
  - `newChat(id: string, now: number, model?: string): Chat` (title `"New chat"`).
  - `type Action` = `chat/new {id, now, model?}` | `chat/select {id}` | `chat/delete {id}` | `chat/setModel {model}` | `chat/setParams {params: Partial<Params>}` | `chat/setSystemPrompt {text}` | `chat/setDraft {text}` | `turn/send {turnId, variantId, user, requestId, promptTokensEstimate, now}` | `turn/rerun {variantId, requestId, promptTokensEstimate, now}` | `turn/setActive {turnId, idx}` | `variant/delta {variantId, text}` | `variant/meta {variantId, meta: Partial<VariantMeta>}` | `variant/finish {variantId, status: "done" | "stopped" | "error", error?: ApiErrorShape}`. `reducer(state, action): PlaygroundState` (pure; `variant/*` actions find the variant in **any** chat; settings actions target the active chat).
  - `buildMessages(priorTurns: Turn[], systemPrompt: string, userText: string): ChatMessage[]`.
  - `STORAGE_KEY = "speedboat.playground"`, `SCHEMA_VERSION = 1`, `MAX_CHATS = 50`; stored shape `{ version: 1, state }`; `serializeState(s): string`; `loadState(raw: string | null, init: { newId: () => string; now: number }): PlaygroundState`; `safeWrite(storage: Pick<Storage, "setItem">, key: string, value: string): boolean`.

- [ ] **Step 1: Write failing tests**

```ts
// reducer
test("send snapshots settings, clears draft, titles chat", ...);  // variant {status:"streaming", model, params, systemPrompt} ; draft ""; title = first 40 chars + "…" when longer
test("delta appends; finish sets status and error", ...);
test("variant actions reach non-active chats", ...);             // stream in chat A continues after selecting chat B
test("rerun appends a variant to the last turn and activates it", ...); // variants.length 2, activeIdx 1
test("rerun replaces an empty errored last variant", ...);       // status "error", content "" → variants.length stays 1, new id
test("setActive clamps index", ...);
test("delete active chat selects most recently updated remaining, or null", ...);
test("setParams merges partial", ...);
// messages
test("system only when non-blank; uses active variant content", ...);
test("skips assistant message with empty content", ...);
// persist
test("round trip", ...);
test("null, garbage, or unknown version → one fresh chat", () => { for (const raw of [null, "{bad", JSON.stringify({ version: 99, state: {} })]) expect(loadState(raw, init).chats).toHaveLength(1); });
test("streaming variants load as stopped", ...);
test("keeps only the 50 most recently updated chats", ...);
test("safeWrite returns false when storage throws", () => expect(safeWrite({ setItem: () => { throw new DOMException("full", "QuotaExceededError"); } }, "k", "v")).toBe(false));
```

- [ ] **Step 2: Run — expect FAIL** · **Step 3: Implement** · **Step 4: Run — expect PASS**
- [ ] **Step 5: Commit** — `feat(web): playground reducer, message builder and versioned persistence`

---

### Task 11: Display helpers — cost, meta row, model list, error copy

**Files:**
- Create: `web/src/lib/cost.ts`, `web/src/lib/models.ts`, `web/src/lib/errorCopy.ts`
- Test: `web/src/lib/cost.test.ts`, `web/src/lib/models.test.ts`, `web/src/lib/errorCopy.test.ts`

**Interfaces:**
- Consumes: `Pricing`, `Model`, `ApiErrorShape` (Task 9); `Variant` (Task 10).
- Produces:
  - `estimateTokens(text: string): number` (`Math.ceil(len / 4)`, 0 for empty); `costUsd(pricing: Pricing | undefined, promptTokens: number, completionTokens: number): number | null`; `formatUsd(n: number | null): string`.
  - `formatMeta(v: Variant, pricing: Pricing | undefined): { ttft: string | null; speed: string | null; tokens: string; cost: string }` — exact values when `meta.promptTokens/completionTokens` set, otherwise `≈`-prefixed estimates from `meta.promptTokensEstimate` and `estimateTokens(v.content)`.
  - `chatModels(models: Model[]): Model[]` (drops models whose `capabilities` exist and lack `"chat"`); `modelLabel(m: Model): string`.
  - `errorCopy(e: ApiErrorShape): string`.

- [ ] **Step 1: Write failing tests**

```ts
test("estimateTokens", () => { expect(estimateTokens("")).toBe(0); expect(estimateTokens("abcd")).toBe(1); expect(estimateTokens("abcde")).toBe(2); });
test("costUsd", () => { expect(costUsd({ input_per_mtok_usd: 0.4, output_per_mtok_usd: 0.8 }, 1000, 500)).toBeCloseTo(0.0008); expect(costUsd(undefined, 1, 1)).toBeNull(); });
test("formatUsd", () => { expect(formatUsd(null)).toBe("—"); expect(formatUsd(0)).toBe("$0"); expect(formatUsd(0.00004)).toBe("<$0.0001"); expect(formatUsd(0.00031)).toBe("$0.0003"); expect(formatUsd(1.234)).toBe("$1.23"); });
test("formatMeta exact", ...);     // ttftMs 182 → "182 ms"; durationMs 2182, completionTokens 80 → speed "40 tok/s"; tokens "12 → 80 tok"
test("formatMeta estimating", ...); // streaming, no usage → tokens starts with "≈", cost starts with "≈", speed null
test("chatModels keeps models without capabilities, drops audio-only", ...);
test("modelLabel omits missing parts", () => expect(modelLabel({ id: "m" })).toBe("m"));  // full: "parasail-llama-3.1-70b-instruct · 131k ctx · $0.40 / $0.80 per Mtok"
test.each([
  ["rate_limited", "Rate limited by Parasail. Wait a moment, then retry."],
  ["upstream_unavailable", "Parasail is having trouble right now. Retry?"],
  ["upstream_unreachable", "Couldn't reach Parasail. Retry?"],
  ["upstream_unauthorized", "The playground's API key was rejected. This is a server configuration issue, not something you did."],
  ["model_not_found", "This model isn't available. Pick another model."],
  ["upstream_dropped", "The response was cut off upstream. The partial text is kept above."],
  ["stream_interrupted", "Lost the connection mid-response. The partial text is kept above."],
  ["app_unreachable", "Couldn't reach the playground server. Retry?"],
])("errorCopy %s", (type, copy) => expect(errorCopy({ type, code: 0, message: "srv", requestId: "r", retryable: true })).toBe(copy));
test("errorCopy invalid_request and unknown types use server message", ...); // invalid_request → "The request was rejected: srv"; "weird" → "srv"
```

- [ ] **Step 2: Run — expect FAIL** · **Step 3: Implement** · **Step 4: Run — expect PASS**
- [ ] **Step 5: Commit** — `feat(web): cost, meta and error copy helpers`

---

### Task 12: Playground UI — golden path

**Files:**
- Create: `web/src/styles/tokens.css`, `web/src/styles/app.css`, `web/src/state/PlaygroundContext.tsx`, `web/src/hooks/useModels.ts`, `web/src/hooks/useConfig.ts`, `web/src/hooks/useRunner.ts`, `web/src/components/{Sidebar,Header,ModelPicker,ParamsPanel,SystemPrompt,Transcript,TurnView,VariantMeta,Markdown,Composer,EmptyState}.tsx`
- Modify: `web/src/App.tsx`, `web/src/main.tsx`

**Interfaces:**
- Consumes: Tasks 9–11.
- Produces:
  - `PlaygroundProvider` (`useReducer(reducer, …, () => loadState(localStorage.getItem(STORAGE_KEY), …))`, writes `serializeState` via `safeWrite` debounced 300 ms); `usePlayground(): { state, dispatch, activeChat: Chat }`.
  - `useModels(): { status: "loading" | "ready" | "error"; models: Model[]; error: ApiErrorShape | null; retry(): void }` (`chatModels` applied). When ready and the active chat's `model` is `""`, dispatch `chat/setModel` with the first model.
  - `useConfig(): AppConfig`.
  - `useRunner(faults: Faults, models: Model[]): { send(text: string): void; rerun(): void; stop(): void; streaming: boolean }` (pricing looked up in `models` by the variant's model) — `send`/`rerun` no-op while streaming or with blank text/no model; build messages via `buildMessages` (rerun: prior turns = all but last, user = last turn's user); `promptTokensEstimate` = sum of `estimateTokens` over messages; measure `ttftMs`/`durationMs` with `performance.now()`; on `done` dispatch `variant/meta` with usage + `costUsd(...)`, then `variant/finish`; `stopped` → finish `stopped`; `ApiError` → finish `error` with `toShape`.

- [ ] **Step 1: Tokens and layout** — `tokens.css` copies BRAND.md color tokens as CSS custom properties (light + `prefers-color-scheme: dark`), type scale, 4px spacing steps, radii; fonts `Inter, system-ui, sans-serif` / `"JetBrains Mono", ui-monospace, monospace` (no font files). Layout: 240px left rail, main column max-width 72rem.

- [ ] **Step 2: Components** — behaviors that must hold:
  - **Sidebar:** "New chat" button; chats by `updatedAt` desc with title + relative time; active highlighted; delete with `confirm()`.
  - **Header:** `ModelPicker` (native `<select>` of `modelLabel`; skeleton while loading; inline error + Retry on failure), `ParamsPanel` (toggle button → panel with temperature/top_p sliders + number inputs, max_tokens, stop as comma-separated (≤4), seed blank = null; footnote "The mock ignores sampling params; the real API applies them.").
  - **SystemPrompt:** `<details>` collapsed by default; summary shows first line or "No system prompt".
  - **Transcript/TurnView:** user text; assistant `Markdown` (react-markdown; `pre` blocks get a "Copy" button → "Copied" for 1.5 s); blinking caret while streaming; `VariantMeta` row: `ttft · speed · tokens · cost · request ID (click to copy)`; "Copy response" and (last turn only) "Re-run" actions; auto-scroll only if the user is at the bottom.
  - **Composer:** autosizing textarea (max 10 rows), Enter sends, Shift+Enter newline; Send/Stop button keeps its width; disabled without a model; draft persisted via `chat/setDraft`.
  - **EmptyState** (no turns): "Pick a model and send a prompt." + suggestions that fill the composer: "Explain prompt caching in 3 bullets.", "Write a Python function that retries an HTTP call with exponential backoff.", "When should I fine-tune instead of writing a longer system prompt?"
  - **Shortcuts (App):** Esc → stop; `/` → focus composer (when focus isn't in an input). Focus returns to the composer after send and stop.

- [ ] **Step 3: Verify** — `pnpm typecheck && pnpm test && pnpm build` pass. Run dev stack (`docker compose up -d mock`, BFF via uvicorn as in Task 5 step 5, `pnpm dev`), then in a browser: pick a model, send, tokens stream with meta row filling in, Stop mid-stream (variant marked stopped, partial kept), switch chats during a stream, reload (history + draft persist), change params and system prompt.

- [ ] **Step 4: Commit** — `feat(web): playground UI golden path`

---

### Task 13: Error states, fault panel, footer

**Files:**
- Create: `web/src/components/{ErrorNotice,FaultPanel,Footer,Toast}.tsx`
- Modify: `web/src/App.tsx`, `web/src/components/TurnView.tsx`

**Interfaces:**
- Consumes: `errorCopy`, `useConfig`, `useRunner(faults, models)`.
- Produces: `ErrorNotice({ error: ApiErrorShape; onRetry?: () => void })` — copy from `errorCopy`, "Request ID `…`" with copy, Retry only when `retryable` (calls `rerun`); `Toast` (`useToast(): (msg: string) => void`, 2 s); `Footer` — "Metrics" link to `dashboardUrl` (new tab) when present, "Fault injection" toggle when `faultsEnabled`, badge "Faults on: 429" / "Faults on: drop after 3" while active; `FaultPanel` — radio `none | 429 | 500 | 503 | 401 | 404`, number "drop after N chunks" (blank = off); sticky until cleared.

- [ ] **Step 1: Implement per Interfaces**; models-load failure uses `ErrorNotice` in the picker area.
- [ ] **Step 2: Verify in the compose stack** (`docker compose up -d --build`, http://localhost:8080): each fault → correct copy + request ID; drop-after-3 keeps partial text; 401 → "server configuration" copy without Retry; `docker compose stop app` → "Couldn't reach the playground server. Retry?" and Retry works after `docker compose start app`; Metrics link opens the Prometheus panels.
- [ ] **Step 3: Commit** — `feat(web): error states, fault injection panel and metrics link`

---

### Task 14: Share links

**Files:**
- Create: `web/src/lib/share.ts`, `web/src/components/ShareButton.tsx`
- Modify: `web/src/state/reducer.ts` (+ test), `web/src/App.tsx`
- Test: `web/src/lib/share.test.ts`, `web/src/state/reducer.test.ts`

**Interfaces:**
- Produces:
  - `type SharePayload = { v: 1; model: string; params: Params; system: string; messages: { role: "user" | "assistant"; content: string }[]; draft?: string }`.
  - `encodeShare(p: SharePayload): Promise<string>` (JSON → `CompressionStream("deflate-raw")` → base64url); `decodeShare(s: string): Promise<SharePayload | null>` (null on any failure, wrong `v`, or missing/ill-typed fields); `payloadFromChat(chat: Chat): SharePayload` (active variants, skips empty assistant content); `startingStateOnly(p: SharePayload): SharePayload` (`messages: []`, `draft` = first user message); `MAX_SHARE_URL_LENGTH = 8000`.
  - Reducer action `chat/importShared {id, payload: SharePayload, now}` → new active chat; each user/assistant pair becomes a turn with one `done` variant (meta nulls, `requestId: ""`, `promptTokensEstimate: 0`); trailing user without assistant → `draft`. (Simplifies the spec's "Continue" step: opening a link imports it straight into a new local chat — the same fork without the extra click.)
  - URL form `${origin}${pathname}#s=<encoded>`. On load with `#s=`: decode → import → `history.replaceState` drops the hash → toast "Opened a shared chat. Your edits stay in this browser."; invalid → banner "This share link is invalid or incomplete." `ShareButton` copies the URL (toast "Link copied"); if longer than the max, `confirm("This chat is too long for a link. Copy a link with the model, params, system prompt and first message instead?")` → share `startingStateOnly`.

- [ ] **Step 1: Write failing tests**

```ts
test("round trip", async () => expect(await decodeShare(await encodeShare(P))).toEqual(P));
test("garbage is null", async () => { for (const s of ["", "!!!", "abc", (await encodeShare(P)).slice(0, 10)]) expect(await decodeShare(s)).toBeNull(); });
test("newer version is null", async () => expect(await decodeShare(await encodeShare({ ...P, v: 2 } as any))).toBeNull());
test("missing params is null", ...);
test("payloadFromChat uses active variants and skips empty assistants", ...);
test("startingStateOnly keeps first user message as draft", ...);
test("importShared builds turns and draft", ...);
```

- [ ] **Step 2: Run — expect FAIL** · **Step 3: Implement** · **Step 4: Run — expect PASS**
- [ ] **Step 5: Verify** — copy link, open in a private window → same model/params/system/messages; truncate the link by 20 chars → invalid banner.
- [ ] **Step 6: Commit** — `feat(web): shareable links`

---

### Task 15: Variants pager + Compare

**Files:**
- Create: `web/src/lib/diff.ts`, `web/src/components/CompareView.tsx`, `web/src/components/VariantPager.tsx`
- Modify: `web/src/components/TurnView.tsx`, `web/src/App.tsx`
- Test: `web/src/lib/diff.test.ts`

**Interfaces:**
- Produces: `diffSettings(a: Variant, b: Variant): string[]` — `"model: a → b"`, `"<param>: x → y"` for each changed param (stop joined by `, `, seed `null` shown as `none`), `"system prompt changed"`; `[]` when identical. `VariantPager` `‹ v2 of 3 ›` (dispatches `turn/setActive`). `CompareView` — two columns: the previous variant (`activeIdx - 1`, or `1` when active is `0`) left, active right; header "What changed: …" joined by ` · `, or "Same settings"; each column has its `VariantMeta`. Compare toggle shown when a turn has ≥ 2 variants. ⌘/Ctrl+Enter → `rerun`.

- [ ] **Step 1: Write failing tests**

```ts
test("identical → []", () => expect(diffSettings(v, v)).toEqual([]));
test("model and temperature", () => expect(diffSettings(v, { ...v, model: "b", params: { ...v.params, temperature: 0.2 } })).toEqual(["model: a → b", "temperature: 0.7 → 0.2"]));
test("system prompt", () => expect(diffSettings(v, { ...v, systemPrompt: "x" })).toEqual(["system prompt changed"]));
test("seed null shown as none", () => expect(diffSettings(v, { ...v, params: { ...v.params, seed: 7 } })).toEqual(["seed: none → 7"]));
```

- [ ] **Step 2: Run — expect FAIL** · **Step 3: Implement** · **Step 4: Run — expect PASS**
- [ ] **Step 5: Verify** — send a prompt, edit the system prompt (use the Task 1 pair), ⌘/Ctrl+Enter, toggle Compare: two different replies side by side with "What changed: system prompt changed"; pager switches the active variant and the next turn uses it.
- [ ] **Step 6: Commit** — `feat(web): re-run variants and compare view`

---

### Task 16: Docs + final verification

**Files:**
- Create: `README.md`, `architecture-notes.md`, `NOTES.md`

- [ ] **Step 1: README** — one-command run (`docker compose up --build`, no `.env` needed); URLs (app :8080, Prometheus :9091, mock Swagger :3001/docs); "Metrics" link + `docker compose exec app python -m app.dashboard`; error drill via the fault panel; dev mode (mock in compose, uvicorn, `pnpm dev`); tests; switching to the real API (`.env`: base URL, key, `BFF_ENABLE_FAULTS=false`); the deliberate mock change.
- [ ] **Step 2: `architecture-notes.md`** — follow every heading of `speedboat-pub/docs/tracks/senior/architecture-notes.md` (~1000 words): at a glance (honest readiness score), ASCII diagram from the spec, auth (key server-side only; the BFF is unauthenticated, so anyone who can reach it spends the key → user auth is next), data model (browser-only, versioned localStorage; tenant model is future work), state (useReducer, why no store/query lib), errors and resilience (one envelope, pre-stream vs mid-stream, no auto-retry yet and why), observability (log fields, metric list, alerts and why each), 3–4 tradeoffs (nginx in front, metrics on an internal port, Prometheus UI instead of Grafana, the mock change), what I'd build next (resilience → user auth → OTel traces; multi-worker metrics; nginx `limit_req` + replicas).
- [ ] **Step 3: `NOTES.md`** — follow `speedboat-pub/docs/tracks/senior/NOTES.md` headings; divergences found (three error envelopes, no `Retry-After`, `_simulate` only fails before streaming, ignored sampling params, reply keyed on last user message, canned `base_url` mismatch, real 401 is plain text, `stream_options.include_usage` needed for streamed usage on OpenAI-compatible servers); time spent computed from the first commit (2026-11-26 17:06 EST) to now, flagged for the user to confirm; the "AI tools used" section drafted and flagged for the user to edit in their own words.
- [ ] **Step 4: Full verification from a clean clone**

Run: `git clone . <session scratchpad>/clone && cd <that clone> && docker compose up -d --build`, then: `cd bff && .venv/bin/pytest -q` (after creating the venv) and `cd web && pnpm install && pnpm test && pnpm typecheck`; `./scripts/check-stream.sh`; the golden path and the fault drill from the spec's Verification section; grep one request ID across `docker compose logs web app`; confirm no prompt text or key in logs; Prometheus targets `up`, 6 dashboard panels with data, and after ~10 repeated drop-after-3 runs `StreamDropRateHigh` goes pending/firing on `/alerts`.
Expected: everything passes; record anything that didn't in `NOTES.md`.

- [ ] **Step 5: Commit** — `docs: README, architecture notes and NOTES`
