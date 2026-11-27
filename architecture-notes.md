# Architecture notes

## At a glance

- **Path(s) shipped:** Path 1, Model Playground (plus the compare-after-re-run and running-cost stretch items) and the Observability extension.
- **Stack (frontend, backend, DB, hosting):** React + TypeScript SPA served by nginx. Vite is only the compiler; runtime deps are `react`, `react-dom` and `react-markdown`. Python FastAPI BFF (httpx, `prometheus_client`). No DB: versioned `localStorage`. Prometheus with alert rules. Docker Compose.
- **What's available via preview URL vs local-only:** Local only. A public deploy is where the missing user auth bites.
- **Estimated production-readiness, 1–10:** **4.** Production-shaped request path: server-side key, one error envelope, correct abort/drop handling, correlated request IDs, metrics and alerts. Held back by: no user identity (anyone reaching the BFF spends the key), no rate limiting, no auto-retry, browser-only data, one process, root containers, no TLS, never run against the real API.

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

- **Identity:** None for end users, the biggest gap. The BFF injects `PARASAIL_API_KEY` from its environment, forwards an allowlisted body, and never forwards the client's `Authorization` header.
- **Token storage / refresh:** No user tokens. The key never reaches the browser, logs or metric labels.
- **What happens on 401:** An upstream 401/403 means the server key is bad. The BFF returns 502 `upstream_unauthorized`, not retryable, and the UI calls it a server configuration issue. Mapped by status, since the real 401 body is plain text.
- **What I'd do differently in production:** Put OIDC (WorkOS/Auth0 or the Parasail console session) in front of the BFF, with an HttpOnly cookie, per-user quotas and spend attribution. Then per-tenant keys.

## Data model

- **Tenancy model (org → user → resource):** None today. Next: `org → user → chat → turn → variant`, with `org_id` on every row and cost rolled up from `chat.stream_end`.
- **What lives in the browser vs the server:** Browser: `{version: 1, state: {chats, activeChatId}}` in one `localStorage` key, capped at 50 chats, debounced writes; other tabs' writes are merged by `updatedAt`. Each variant snapshots its `model`, `params` and `systemPrompt`, so Compare can say what changed. Share links carry the chat in the URL fragment, so prompts never reach server logs. Server: only the model catalog.
- **Migrations / schema-evolution story:** Deep validation on load drops corrupt chats; streaming variants load as stopped. A version mismatch resets state today; v2 needs a `migrate` step. Share payloads carry `v: 1`.

## State management

- **Client-side state choice (and why not the alternative):** `useReducer` + Context with a pure, unit-tested reducer: one screen, about 15 actions, two fetches. A store adds little; a query library fits an abortable stream badly.
- **Server-side caching or invalidation, if any:** The BFF model catalog only (5-minute TTL).
- **What I'd change at 10×:** Batch token deltas per animation frame (today every delta re-renders), move history server-side, and virtualize long transcripts.

## Error & resilience

- **Where the retry boundary lives:** With the user, through a Retry button on retryable errors. There is no automatic retry yet. Retry is only safe before the first byte; after it, it double-spends.
- **What happens when a stream drops mid-request:** The BFF opens upstream before responding, so pre-stream failures return a real HTTP status with `{error:{type, code, message, request_id, retryable}}`. After the first byte, a drop or upstream error frame becomes one final normalized SSE error event (type `upstream_dropped` or the normalized upstream type such as `rate_limited`; the outcome is recorded as `upstream_dropped` or `upstream_error`). The UI keeps the partial text, marked Incomplete. Stop aborts through nginx, and the BFF closes upstream and records `client_aborted`.
- **What happens when the mock returns 429 (you can simulate this):** The BFF returns 429 `rate_limited`, marked retryable. The UI shows the request ID and Retry. The mock sends no `Retry-After`.
- **What I'd add for production that I didn't add here:** Pre-first-byte retry with jittered backoff, a circuit breaker, nginx `limit_req`, and a React error boundary.

## Observability

- **Logs:** JSON on stdout. nginx writes an access line with `request_id`. The BFF writes one `http.request` line per request and one `chat.stream_end` per stream (outcome, TTFT, duration, chunks, tokens, cost, error type, injected). A valid client `X-Request-ID` is kept, otherwise the edge mints one; it is also forwarded upstream. Message content is never logged.
- **Metrics:** HTTP requests and duration, `upstream_requests_total{status}`, TTFT and stream-duration histograms, `llm_stream_outcomes_total{outcome}`, tokens, cost, and active streams. The `model` label is a catalog id or `other`, which keeps cardinality bounded.
- **Traces (if any):** None; with this few hops, request IDs suffice.
- **What I'd alert on first:**
  - `UpstreamUnauthorized`: the key is broken and everyone is down.
  - `UpstreamErrorRateHigh`: 5xx/429 above 5% for 2m.
  - `StreamDropRateHigh`: drops above 5% for 2m. A dropped stream still logs HTTP 200, so this alert is the only signal.
  - `TTFTp95High`: above 2s for 5m, raised as a ticket.

  Known gaps are in `NOTES.md`.

## Tradeoffs I'd defend

1. **nginx in front of the BFF**, rather than FastAPI serving the SPA. The edge mints request IDs, caches assets, and is where `limit_req` and replicas go at 10×. Cost: a hop that can buffer SSE, which is why `scripts/check-stream.sh` asserts the first event arrives in under 0.6s.
2. **`/metrics` on an internal port.** nginx does not route it, so it needs no auth. Cost: one more listener thread.
3. **The Prometheus UI as the dashboard**, not Grafana. One fewer service, and the panels are a Python list rendered into a `/graph?g0…g5` link. Cost: a plain dashboard and a version-coupled URL format.
4. **Changing the vendored mock.** It hashed only the last user message, so a re-run after a system-prompt edit returned identical text and Compare looked broken. One line now hashes the system prompt too (documented).

## What I'd build next

- **Resilience first:** pre-first-byte retry with jittered backoff that honors `Retry-After`, a retry budget, and a "retrying 2/3" state in the UI. The most visible failure on a rate-limited key, contained in the BFF.
- **User auth second:** an OIDC session at the edge, per-user quotas, then tenant-scoped server history. The largest risk, but it gates public deployment rather than local use, and needs product decisions first.
- **OTel traces third:** worth it once there are more hops.
- **Scale:** one worker per container (or Prometheus multiprocess mode) behind an nginx `upstream` block, with per-user `limit_req`.
