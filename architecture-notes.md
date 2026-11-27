# Architecture notes

## At a glance

- **Path(s) shipped:** Path 1, Model Playground (including the "compare after re-run" and running-cost stretch items), plus the Observability extension.
- **Stack (frontend, backend, DB, hosting):** React + TypeScript SPA (Vite only as the compiler; runtime deps `react`, `react-dom`, `react-markdown`) served by nginx. Python BFF (FastAPI, httpx, `prometheus_client`). No DB: history lives in versioned `localStorage`. Prometheus with recording and alert rules. Docker Compose.
- **What's available via preview URL vs local-only:** Local only (`docker compose up --build`). No preview: a public deploy is exactly where the missing user auth bites (see Auth).
- **Estimated production-readiness, 1–10:** **4.** The request path is production-shaped (server-side key, one error envelope, correct abort/drop semantics, correlated request IDs, metrics and alerts). What keeps it at 4: no user identity (anyone who reaches the BFF spends the key), no rate limiting, no automatic retry, browser-only data, a single process, containers running as root, no TLS, and it has never run against the real API.

## Architecture diagram

```
browser ──X-Request-ID──▶ nginx (web :8080) ──/api──▶ app: FastAPI BFF (:8000) ──Bearer key──▶ PARASAIL_BASE_URL
  │ SPA, localStorage       │ static SPA                 │ allowlist body, normalize errors       (mock :3001 | real)
  │ share link in #fragment │ JSON access log w/ id      │ JSON logs to stdout, chat.stream_end
  ◀────── SSE ──────────────┘ proxy_buffering off        └─ /metrics on internal :9464
                                                               ▲ scrape 5s
                                                         prometheus (:9091) + rules.yml
                                                           /graph?g0..g5 dashboard, /alerts
```

## Auth

- **Identity:** None for end users, and this is the biggest gap. The browser talks same-origin to nginx. The BFF reads `PARASAIL_API_KEY` from its environment, builds the upstream headers itself, and forwards an allowlisted body; it never passes on the client's `Authorization` header. Calling the mock directly (it allows CORS `*`) would ship the key to every visitor.
- **Token storage / refresh:** There are no user tokens. The key never reaches the browser, logs, or metric labels. In verification, nginx and BFF logs had zero `psk-` matches.
- **What happens on 401:** An upstream 401/403 means the server's key is bad, not the user's. The BFF returns 502 `upstream_unauthorized` (not retryable), and the UI says it is a server configuration issue. The mapping uses the status code, not the body, because the real API's 401 body is short text while the mock's is JSON.
- **What I'd do differently in production:** Add user identity in front of the BFF (OIDC through WorkOS/Auth0, or the Parasail console session) with an HttpOnly session cookie, per-user quotas, and attribution of spend. Later, per-tenant keys from a secret manager.

## Data model

- **Tenancy model (org → user → resource):** None today; one browser profile is the whole world. Next shape: `org → user → chat → turn → variant`, with `org_id` on every row and cost rolled up from `chat.stream_end`.
- **What lives in the browser vs the server:** The browser stores `{version: 1, state: {chats, activeChatId}}` under one `localStorage` key, capped at 50 chats, with writes debounced and flushed on `pagehide`. Each `Variant` snapshots its own `model, params, systemPrompt`, which is what lets Compare say what changed. Share links put deflated JSON in the URL fragment, so prompts never reach server logs. The server holds only the model catalog (5-minute TTL, used for pricing and metric labels).
- **Migrations / schema-evolution story:** Loading validates deeply. Corrupt chats are dropped, unreadable storage falls back to a fresh state, and variants that were streaming come back as stopped. A version mismatch currently discards state; a `migrate` step is the first job of any v2. Share payloads carry `v: 1` and reject unknown versions.

## State management

- **Client-side state choice (and why not the alternative):** One `useReducer` with Context and a pure, unit-tested reducer. One screen, about 15 actions, two fetches: a store library adds little, and a query library models a long-lived, abortable stream badly.
- **Server-side caching or invalidation, if any:** Only the BFF model catalog (TTL 5 min; `GET /api/models` refreshes it).
- **What I'd change at 10×:** Batch token deltas per animation frame (each delta re-renders today), move history to the server behind the tenant model, and virtualize long transcripts.

## Error & resilience

- **Where the retry boundary lives:** With the user, through Retry on retryable errors. There is no automatic retry yet, on purpose. A retry is only safe before the first byte; after that it double-spends and replaces text the user is reading. Doing it right (honoring `Retry-After`, a budget, visible UI) is the next extension, not a naive loop.
- **What happens when a stream drops mid-request:** The BFF opens upstream before responding, so pre-stream failures get a real status and the envelope `{error:{type, code, message, request_id, retryable}}`. After the first byte, a failure becomes one final SSE `data: {"error": …}` event (`upstream_dropped`, retryable). The UI keeps the partial text, marks it Incomplete and offers Retry. On Stop, the abort propagates through nginx, and the BFF closes upstream in a shielded scope and records `client_aborted`.
- **What happens when the mock returns 429 (you can simulate this):** The BFF returns `rate_limited` (429, retryable) and the UI says "wait a moment, then retry", with the request ID and a Retry button. The mock sends no `Retry-After`.
- **What I'd add for production that I didn't add here:** Pre-first-byte retry in the BFF with jittered backoff, a circuit breaker, nginx `limit_req`, and a React error boundary (there is none).

## Observability

- **Logs:** JSON on stdout. nginx logs `request_id, uri, status, request_time, upstream_response_time`. The BFF writes one `http.request` line per request and one `chat.stream_end` per stream (`model, outcome, ttft_ms, duration_ms, chunks, prompt_tokens, completion_tokens, cost_usd, error_type, injected`). A valid client `X-Request-ID` is kept; otherwise the edge mints one, and it is forwarded upstream. No message content is logged.
- **Metrics:** `bff_http_requests_total`, `bff_http_request_duration_seconds`, `upstream_requests_total{endpoint,status}`, `llm_ttft_seconds`, `llm_stream_duration_seconds`, `llm_stream_outcomes_total{outcome}`, `llm_tokens_total{kind}`, `llm_cost_usd_total`, `llm_active_streams`. The `model` label is a catalog id or `other`, which keeps cardinality bounded.
- **Traces (if any):** None. With these few hops, a shared request ID covers most of what traces would.
- **What I'd alert on first:**
  - `UpstreamUnauthorized`: the key is broken and every user is down.
  - `UpstreamErrorRateHigh`: 5xx/429 above 5% for 2m, meaning provider trouble or the shared key's rate limit.
  - `StreamDropRateHigh`: over 5% for 2m. A dropped stream still logs HTTP 200, so this is the only signal for it.
  - `TTFTp95High`: above 2s for 5m, as a ticket.

  Known flaw found in verification: `increase()` misses the first sample of a new label set, so the first-ever 401 does not fire `UpstreamUnauthorized`.

## Tradeoffs I'd defend

1. **nginx in front of the BFF**, not FastAPI serving the SPA. This is the real-world shape: the edge mints request IDs, caches assets, and is where `limit_req` and replicas go at 10×. The cost is a hop that can buffer SSE, so `scripts/check-stream.sh` asserts the first event arrives in under 0.6s, well before `[DONE]`.
2. **`/metrics` on an internal port.** It cannot be reached through nginx, so it needs no auth. The cost is one more listener thread.
3. **The Prometheus UI as the dashboard**, not Grafana. That is one fewer service and no provisioning: the panels are a Python list rendered into a `/graph?g0…g5` link. The cost is a plain dashboard and a URL format tied to the pinned Prometheus version.
4. **Changing the vendored mock.** It hashed only the last user message, so re-running after a system-prompt edit returned identical text and Compare looked broken. One line now also hashes the system prompt. Documented in both READMEs.

## What I'd build next

- **Resilience first:** pre-first-byte retry with jittered backoff honoring `Retry-After`, a retry budget, and "retrying 2/3" UI. It is the most visible failure on a rate-limited key and stays inside the BFF.
- **User auth second:** an OIDC session at the edge, per-user quotas, then tenant-scoped server history. It is the largest risk, but it gates public deployment rather than local use, and it needs product decisions (whose identity, which provider).
- **OTel traces third:** they pay off once there are more hops than browser → nginx → BFF → upstream.
- **Scale:** Prometheus multiprocess mode or one worker per container behind an nginx `upstream` block, plus per-user `limit_req`.
