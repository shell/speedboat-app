# Speedboat take-home — Senior track, Path 1 Model Playground + Observability

## Context

Senior Full-Stack take-home for Parasail Speedboat (brief: `speedboat-pub/docs/tracks/senior/README.md`,
path: `speedboat-pub/docs/paths/01-playground.md`). Build a model playground the way we'd ship it to
production, plus **one** production-shape extension built well enough to defend — the user chose
**Observability**. Reviewers weight end-to-end craft > production-shape thinking > tradeoff fluency >
UX defaults > visual craft; they try the golden path **and** error cases, read `architecture-notes.md`
first, and skim the **auth surface**. "Polish over scope"; focused take-home, not a weekend project.

`speedboat-app/` is an empty git repo (user ran `git init`; branch `master`, no commits) → greenfield.
User stopped their `:3001` mock, so the compose mock can own host port 3001.

## Decisions

| Decision | Choice | Who |
|---|---|---|
| Path | 1 — Playground | user |
| Extension | Observability: JSON logs + request IDs + Prometheus `/metrics`; no traces, no Grafana | user |
| Metrics stack | Prometheus in compose, pre-configured scrape + `rules.yml` (recording + alert rules) | user |
| Dashboard | Prometheus's own graph UI via one pre-built multi-panel link (README + app footer) + built-in Alerts page | user |
| Stack | React + TS frontend, Python BFF | user |
| **Minimal-tech rule** | Fewer technologies, each defensible; prefer platform built-ins | user |
| Side-by-side | "Compare last re-run": re-run keeps the old answer as a variant; Compare toggle shows old vs new | user |
| Frontend details | **Vite only as compiler/dev server** (TS+JSX need a build step). State: `useReducer` + Context; localStorage via small `usePersisted` hook. Models: plain `fetch` in a hook. Styling: plain CSS + custom properties (tokens seeded from `speedboat-pub/docs/tracks/mid-junior/BRAND.md`). Markdown: `react-markdown` only. Share: native `CompressionStream` + base64url. Runtime deps: `react`, `react-dom`, `react-markdown`. | my call |
| Edge | **nginx in front** (real-world shape; later home for load balancing app replicas, `limit_req`, caching at 10×): serves the built SPA, reverse-proxies `/api` → FastAPI with SSE-safe settings | user |
| BFF details | FastAPI + uvicorn, httpx, `prometheus_client`; stdlib `logging` + small JSON formatter + contextvar request ID; `requirements.txt`. `/metrics` on a separate internal port (not routed through nginx). Single uvicorn worker (multiprocess metrics = a 10× note). | my call |
| Tests | pytest + `httpx.MockTransport` (BFF); Vitest (web pure logic) | my call |
| Next (named in notes, not built) | 1) Resilience/retry-backoff, 2) Real user auth (today anyone reaching the app can spend the key), 3) OTel traces | my call |

## Recon findings that shape the design

1. Mock allows CORS `*` → browser could call it directly, but that ships the `psk-` key to clients. **BFF holds the key**; browser talks same-origin only.
2. Three upstream error envelopes: `{error:{…}}` (simulated, 401), `{detail:{error:{…}}}` (404 `model_not_found`, 400s), `{detail:[…]}` (422). BFF normalizes all.
3. 429 has no `Retry-After`.
4. `_simulate` only fails *before* the stream → need our own mid-stream-drop fault.
5. Mock ignores `max_tokens/stop/seed/temperature`, and picks the canned reply from the **last user message only** → editing the system prompt and re-running returns identical text, making Compare look broken. **My call:** in our vendored mock copy, include the system prompt in `_pick_response`'s hash (one-line change, documented). `speedboat-pub/` stays unchanged.
6. Final stream chunk carries `usage` → exact cost at end; live estimate during the stream.
7. Canned reply hardcodes `base_url="https://api.parasail.io/v1"` vs documented `/api/v1/openai` → NOTES divergence item.
8. Local: Python 3.15, Node 24, pnpm, uv, Docker (Rancher). Host `:3001` is now free → compose mock publishes 3001 (Swagger/curl stay as documented). A local `prometheus` container is restart-looping with no published ports → no conflict.

## Architecture

```
browser ──X-Request-ID──▶ nginx (web) ──/api──▶ app (FastAPI) ──▶ PARASAIL_BASE_URL (mock :3001 | real)
            │  static SPA    │ JSON access log      ├─ stdout JSON logs
            ◀────────────────┘ w/ request_id        └─ /metrics (internal port) ◀── scrape 5s ── prometheus (+ rules.yml)
                                                                                                └─ /graph?g0..g5 "dashboard", /alerts
```

### Repo layout (`speedboat-app/`, existing empty git repo)
```
web/                 React TS app + Dockerfile (node build → nginx image) + nginx.conf
bff/                 FastAPI app: app/main.py, routes/, upstream.py, errors.py, obs/logging.py, obs/metrics.py; tests/; Dockerfile
mock/                vendored copy of speedboat-pub/backend (+ the one-line pick change)
ops/prometheus/      prometheus.yml (scrape app), rules.yml (recording + alert rules)
docker-compose.yml   mock (host 3001) + app (internal) + web/nginx (host port for the UI) + prometheus
.env.example         PARASAIL_BASE_URL, PARASAIL_API_KEY, BFF_ENABLE_FAULTS, DASHBOARD_URL
README.md  architecture-notes.md  NOTES.md   (latter two from speedboat-pub/docs/tracks/senior/ templates)
```

### nginx spec (web/nginx.conf)
- Serves the built SPA (`try_files … /index.html`); long cache for hashed assets, no-cache for `index.html`.
- `location /api/` → `proxy_pass http://app:8000`; SSE-safe: `proxy_buffering off`, `proxy_http_version 1.1`, `proxy_set_header Connection ""`, long `proxy_read_timeout`.
- Request ID at the edge: pass the client's `X-Request-ID` through, or set nginx's `$request_id` when it's missing → correlation starts at the edge.
- JSON `log_format` including `request_id`, `upstream_response_time`, `status` → the same ID greps across nginx + app logs.
- Not exposed: `/metrics` (lives on the app's internal port only).
- 10× notes (not built): `upstream` block with multiple app replicas, `limit_req` per IP, gzip/brotli, nginx metrics via exporter.

### BFF spec
- **Routes:** `GET /api/models` (pass-through), `POST /api/chat/completions` (SSE pass-through), `GET /api/config` (`{faults_enabled, dashboard_url}`), `GET /healthz`. `/metrics` on internal port.
- **Request hygiene:** allowlist chat body fields (`model, messages, temperature, top_p, max_tokens, stop, seed, stream`); never forward client `Authorization`; inject `Bearer $PARASAIL_API_KEY`.
- **Request ID:** accept `X-Request-ID` matching `^[A-Za-z0-9_-]{8,64}$`, else generate; contextvar on every log line; forward upstream; echo in response header (sent before the first stream byte).
- **Error normalization** → `{error:{type, code, message, request_id, retryable}}`:
  - upstream 401/403 → 502 `upstream_unauthorized` (server misconfig), not retryable
  - 404 → 404 `model_not_found`; 400/422 → 400 `invalid_request`; not retryable
  - 429 → 429 `rate_limited`, retryable; 5xx → 502/503 `upstream_unavailable`, retryable
  - connect error/timeout → 504 `upstream_unreachable`, retryable
  - mid-stream failure → final SSE `data: {"error":{…}}` then close
- **Streaming:** httpx stream; client disconnect cancels upstream; read timeout = stall detector. Outcome ∈ `completed | client_aborted | upstream_error | upstream_dropped`.
- **Logs (JSON to stdout):** one access line per request; one `chat.stream_end` summary: `request_id, model, upstream_status, ttft_ms, duration_ms, outcome, chunks, prompt_tokens, completion_tokens, cost_usd, error_type, injected`. **Never** log message content, the key, or auth headers.
- **Metrics:** `bff_http_requests_total{route,method,status}`, `bff_http_request_duration_seconds{route}`, `upstream_requests_total{endpoint,status}`, `llm_ttft_seconds{model}`, `llm_stream_duration_seconds{model}`, `llm_stream_outcomes_total{model,outcome}`, `llm_tokens_total{model,kind}`, `llm_cost_usd_total{model}`, `llm_active_streams`. `model` label limited to known models (else `other`). Pricing from a cached `/v1/models` fetch.
- **Dev faults** (only when `BFF_ENABLE_FAULTS=true`; on in compose, off by default): `X-Debug-Simulate: <code>` → upstream `?_simulate=`; `X-Debug-Drop-After: <n>` → cut the stream after n chunks (outcome `upstream_dropped`, `injected=true`).

### Prometheus (ops/prometheus)
- `prometheus.yml`: scrape `app:<metrics-port>` every 5s; load `rules.yml`. Pin a specific image tag; publish on a non-default host port.
- `rules.yml` recording rules: request rate, error ratio, TTFT p50/p95 (`histogram_quantile`), stream outcome rates.
- Alert rules (shown on `/alerts`, no Alertmanager): `UpstreamErrorRateHigh` (5xx/429 ratio > threshold for 2m), `TTFTp95High`, `StreamDropRateHigh`, `UpstreamUnauthorized` (any → page; key misconfig).
- **Dashboard link:** one `/graph?g0.expr=…&g0.tab=0&g0.range_input=15m&g1…g5` URL with 6 panels (requests/s + error %, TTFT p50/p95, stream outcomes, active streams, tokens/s, cost/min). Exposed in README and as `dashboard_url` → app footer "Metrics" link. Verify the multi-panel URL format against the pinned Prometheus version.

### Web spec
- **Layout:** left rail (recent chats, New), main column (model picker + params popover, collapsible system prompt, transcript, composer); footer with Metrics link + fault panel toggle (when enabled). Light/dark via tokens.
- **Model picker:** from `/api/models`; hide models whose `capabilities` lack `chat` (treat a missing field as chat, for real-API safety); show context length + price.
- **Streaming:** fetch + ReadableStream SSE parser (per cookbook), AbortController for Stop. Markdown with copyable code blocks; streaming caret.
- **Per-response meta row:** TTFT (client-measured), tok/s, tokens, cost (`≈` while streaming, exact on final usage), request ID (copy).
- **Params:** temperature, top_p, max_tokens, stop (chips), seed — apply to the next run; small note that the mock ignores them.
- **Variants & Compare:** Turn = `{user, variants[], activeIdx}`; variant snapshots `{model, params, systemPrompt, content, status, meta}`. "Re-run" (⌘/Ctrl+Enter) regenerates the last turn with current settings → new variant; pager `‹ v1 | v2 ›`; Compare toggle shows two variants side by side with a "what changed" header. Later turns use the active variant as context.
- **History:** reducer state persisted to localStorage by `usePersisted`, capped (e.g. 50 chats), versioned schema with a migrate function.
- **Share:** `#s=<base64url(deflate(JSON {v:1, model, params, system, messages}))>`; opening shows the shared state pre-filled, "Continue" forks into a new local chat; if too long, offer "share starting state only".
- **States:** empty (suggested prompts), models loading skeleton, app unreachable, `model_not_found`, `rate_limited`, `upstream_unavailable`, `upstream_unauthorized` ("playground's API key was rejected — server config"), stream dropped (keep partial text, mark incomplete). Every error shows request ID + Retry where retryable.
- **Shortcuts:** Enter send, Shift+Enter newline, Esc stop, ⌘/Ctrl+Enter re-run, `/` focus composer. Focus returns to composer after send/stop.
- **Fault panel:** only when `faults_enabled`; choose a simulate code or drop-after-N for the next request.

## Phases (each ends committed + green)

1. **Scaffold:** in the existing `speedboat-app` repo: vendor mock (+ pick change), Dockerfiles + nginx.conf + compose skeleton (mock, app, web, prometheus), `.env.example`, `.gitignore`, README stub.
2. **BFF core (TDD):** upstream client, models route, chat SSE proxy with abort, error normalization, request IDs. Verify SSE streams token-by-token *through nginx* (no buffering).
3. **Observability (TDD):** JSON logging, metrics + internal metrics port, stream summary, dev faults, `/api/config`; `prometheus.yml`, `rules.yml`, dashboard link.
4. **Web core:** tokens/layout, model picker, composer + system prompt, SSE parser (Vitest), streaming render, Stop, params, meta row, error states.
5. **History + share** (Vitest for codec/migrations).
6. **Variants + Compare.**
7. **Polish & docs:** shortcuts, focus, empty/loading states, `architecture-notes.md`, `NOTES.md`, README one-command run. Optional preview deploy (ask first).

**Cut order if time runs short:** Compare → share size-guard → fault panel UI (keep header-based faults).

## After approval

1. Save this design to `speedboat-app/docs/superpowers/specs/2026-11-26-playground-design.md` (committed).
2. Invoke `superpowers:writing-plans` to turn the phases into a TDD task plan, then execute it.
3. Track wall-clock time from the start for `NOTES.md`.

## Verification

- `pytest` (BFF) and `pnpm test` (web) green.
- `docker compose up` from a clean clone → open the app; golden path: pick model, send, tokens stream, Stop mid-stream, re-run + Compare, reload (history persists), share link opens pre-filled in a new tab.
- Error drill via fault panel: 429, 503, 500, 401→`upstream_unauthorized`, drop-after-3 (partial text kept), unknown model → `model_not_found`; each shows a request ID.
- `docker compose logs web app | grep <request_id>` → nginx access line + app access line + one `chat.stream_end` with the right outcome; no prompt text or key in logs.
- `curl -N` a chat through nginx → chunks arrive incrementally (not one burst at the end); Stop in the UI → app logs `outcome=client_aborted`.
- Prometheus Targets page shows the app `UP`; dashboard link renders all 6 panels with data after the drill; Alerts page shows `StreamDropRateHigh` / `UpstreamErrorRateHigh` going pending/firing after repeated faults.
- If a real key exists: flip `PARASAIL_BASE_URL` to prod, faults off, rerun the golden path.
