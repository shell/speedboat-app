# Architecture notes

## At a glance

- **Path(s) shipped:** Path 1, Model Playground (plus the compare-after-re-run and running-cost stretch items) and the Observability extension.
- **Stack (frontend, backend, DB, hosting):** React + TypeScript SPA served by nginx. Vite is only the compiler; runtime deps are `react`, `react-dom` and `react-markdown`. Python FastAPI BFF (httpx, `prometheus_client`). No DB: versioned `localStorage`. Prometheus with alert rules. Docker Compose.
- **What's available via preview URL vs local-only:** Local only. A public deploy is where the missing user auth bites.
- **Estimated production-readiness, 1–10:** **4.** Production-shaped request path: server-side key, one error envelope, deterministic stream cleanup (abort, drop, or a client that leaves before the first byte), correlated request IDs, metrics and alerts. Held back by: no user identity (anyone reaching the BFF spends the key), no rate limiting, no auto-retry, browser-only data, one process, root containers, no TLS, never run against the real API.

## Architecture diagram

```mermaid
flowchart TB
  SPA["Browser: React SPA<br/>history in localStorage<br/>share link in the URL fragment"]
  NG["nginx :8080<br/>static SPA, request ID at the edge<br/>JSON access log, proxy_buffering off"]
  subgraph BFF["app: FastAPI BFF :8000"]
    MW["ObservabilityMiddleware<br/>ErrorBoundaryMiddleware"]
    R["routes/<br/>models, chat, config, healthz"]
    CH["chat/<br/>ChatService, RelayStream, telemetry"]
    PS["parasail/<br/>ParasailClient, ModelCatalog<br/>error + SSE mapping"]
    OBS["obs/<br/>JSON logs, request ID, Metrics"]
  end
  UP[("Parasail API<br/>mock :3001 or real")]
  PROM["Prometheus :9091<br/>rules.yml, /graph, /alerts"]

  SPA -- "fetch + SSE, X-Request-ID" --> NG
  NG -- "/api/*" --> MW --> R
  R --> CH --> PS
  R --> PS
  PS -- "Bearer key, X-Request-ID<br/>pooled httpx, max 100 conns" --> UP
  CH -. "stream_end log + metrics" .-> OBS
  PS -. "on_result hook" .-> OBS
  PROM -- "scrape :9464 every 5s (internal port)" --> OBS
```

Dependencies point one way: `routes → chat → parasail → errors`, with `obs` as a leaf they all report into. `errors.py`, `parasail/` and `chat/stream.py` import no FastAPI, Starlette or Pydantic; a subprocess import test enforces it. `ParasailClient` knows nothing about metrics or request context: `main.py` injects a result hook and a request-ID getter. Routes get services through typed `Depends` providers, never `app.state`.

## Auth

- **Identity:** None for end users, the biggest gap. The BFF injects `PARASAIL_API_KEY` from its environment, forwards an allowlisted body (Pydantic model with bounds), and never forwards the client's `Authorization` header.
- **Token storage / refresh:** No user tokens. The key never reaches the browser, logs or metric labels.
- **What happens on 401:** An upstream 401/403 means the server key is bad. The BFF returns 502 `upstream_unauthorized`, not retryable, and the UI calls it a server configuration issue. Mapped by status, since the real 401 body is plain text. `UpstreamUnauthorized` pages on the first one.
- **What I'd do differently in production:** OIDC (WorkOS/Auth0 or the Parasail console session) in front of the BFF, with an HttpOnly cookie, per-user quotas and spend attribution. Then per-tenant keys.

## Data model

- **Tenancy model (org → user → resource):** None today. Next: `org → user → chat → turn → variant`, with `org_id` on every row and cost rolled up from `chat.stream_end`.
- **What lives in the browser vs the server:** Browser: `{version: 1, state: {chats, activeChatId}}` in one `localStorage` key, capped at 50 chats, debounced writes, flushed on `pagehide`. One tab at a time: with two open, the last write wins. Each variant snapshots its `model`, `params` and `systemPrompt`, so Compare can say what changed. Share links carry the chat in the URL fragment, so prompts never reach server logs. Server: only the model catalog.
- **Migrations / schema-evolution story:** Deep validation on load drops corrupt chats; streaming variants load as stopped. A version mismatch resets state today; v2 needs a `migrate` step. Share payloads carry `v: 1`. The public error vocabulary is one `ErrorType` enum, pinned by a contract test, because `web/src/lib/errorCopy.ts` branches on it.

## State management

- **Client-side state choice (and why not the alternative):** `useReducer` + Context with a pure, unit-tested reducer: one screen, about 15 actions, two fetches. A store adds little; a query library fits an abortable stream badly.
- **Server-side caching or invalidation, if any:** The BFF model catalog only (5-minute TTL). It feeds the `model` metric label and cost; a failed refresh is logged and never breaks chat.
- **What I'd change at 10×:** Batch token deltas per animation frame (today every delta rebuilds the state tree and re-renders the transcript; only finished messages' Markdown is memoized), move history server-side, and virtualize long transcripts.

## Error & resilience

- **Where the retry boundary lives:** With the user, through a Retry button on retryable errors. No automatic retry yet: retry is only safe before the first byte; after it, it double-spends.
- **What happens when a stream drops mid-request:**

  ```mermaid
  sequenceDiagram
    participant B as Browser
    participant A as BFF
    participant P as Parasail
    B->>A: POST /api/chat/completions (via nginx, unbuffered)
    A->>P: open stream (stream_options.include_usage)
    alt non-2xx before any byte
      P-->>A: 401, 404, 429, 5xx or connect error
      A-->>B: JSON envelope with the mapped status
    else 2xx
      A-->>B: 200 text/event-stream + X-Request-ID
      loop each chunk
        P-->>A: data delta
        A-->>B: same payload, relayed as-is
      end
      alt upstream sends DONE
        A-->>B: DONE frame (completed)
      else error frame or early EOF
        A-->>B: one normalized error event (upstream_error or upstream_dropped)
      else user presses Stop, or leaves before the first byte
        B--xA: connection closed
        A->>P: close upstream, shielded from cancellation (client_aborted)
      end
      A->>A: chat.stream_end + metrics, exactly once
    end
  ```

  The BFF opens upstream before responding, so pre-stream failures get a real HTTP status. After the first byte, the UI keeps the partial text marked Incomplete. `RelayStream.aclose()` is idempotent and `ClosingStreamingResponse` always calls it, so the upstream connection and the `llm_active_streams` gauge are released even when the response fails before iteration starts.
- **What happens when the mock returns 429 (you can simulate this):** The BFF returns 429 `rate_limited`, marked retryable. The UI shows the request ID and Retry. The mock sends no `Retry-After`.
- **What I'd add for production that I didn't add here:** Pre-first-byte retry with jittered backoff, a circuit breaker, nginx `limit_req`, and a React error boundary. The upstream pool is capped explicitly (`DEFAULT_LIMITS`: 100 connections per process). Stream 101 waits 5s and then fails as 504 `upstream_unreachable`; it deserves its own error type and a pool-wait metric.

## Observability

- **Logs:** JSON on stdout. nginx writes an access line with `request_id`. The BFF writes one `http.request` line per request (uvicorn's own access log is off) and one `chat.stream_end` per stream (outcome, TTFT, duration, chunks, tokens, cost, error type, injected). A valid client `X-Request-ID` is kept, otherwise the edge mints one; it is forwarded upstream and returned in every error. Message content is never logged.
- **Metrics:** HTTP requests and duration, `upstream_requests_total{endpoint,status}`, TTFT and stream-duration histograms, `llm_stream_outcomes_total{outcome}`, tokens, cost, active streams. Served on an internal port nginx doesn't route. The `model` label is a catalog id or `other`, and the route label is the matched template or `other`, so cardinality is bounded. Outcome and upstream-status series are pre-created at 0, so the first failure is a 0 → 1 step.
- **Traces (if any):** None; with this few hops, request IDs suffice.
- **What I'd alert on first:**
  - `UpstreamUnauthorized`: the key is broken and everyone is down.
  - `UpstreamErrorRateHigh`: 5xx/429/transport errors above 5% for 2m.
  - `StreamDropRateHigh`: drops above 5% for 2m. A dropped stream still logs HTTP 200, so this alert is the only signal.
  - `TTFTp95High`: above 2s for 5m, raised as a ticket.

  Rules are unit-tested with `promtool`. Known gaps are in `NOTES.md`.

## Tradeoffs I'd defend

1. **nginx in front of the BFF**, rather than FastAPI serving the SPA. The edge mints request IDs, caches assets, and is where TLS, HTTP/2, `limit_req` and replicas go at 10×. Cost: a hop that can buffer SSE, which is why `scripts/check-stream.sh` asserts the first event arrives in under 0.6s.
2. **A framework-free core with injected hooks.** Domain code raises one `ApiError`; only `error_handlers.py` turns it into HTTP. The Parasail client reports results through a callable instead of owning metrics. Cost: a little indirection in `main.py`. Gain: every stream path (drop, abort, never-started) is unit-tested without a server, with `httpx.MockTransport` standing in for Parasail.
3. **The Prometheus UI as the dashboard**, not Grafana. One fewer service; the panels are a Python list rendered into a `/graph?g0…g5` link. Cost: the six panels stack in one column without titles, and the URL format is tied to the Prometheus version.
4. **Changing the vendored mock.** It hashed only the last user message, so a re-run after a system-prompt edit returned identical text and Compare looked broken. One line now hashes the system prompt too (documented).

## What I'd build next

- **Resilience first:** pre-first-byte retry with jittered backoff that honors `Retry-After`, a retry budget, and a "retrying 2/3" state in the UI. The most visible failure on a rate-limited key, contained in the BFF.
- **User auth second:** an OIDC session at the edge, per-user quotas, then tenant-scoped server history. The largest risk, but it gates public deployment rather than local use, and needs product decisions first.
- **OTel traces third:** worth it once there are more hops.
- **Scale:** TLS with HTTP/2 at nginx (over HTTP/1.1 a browser holds 6 connections per origin, and each SSE stream pins one), then app replicas behind an nginx `upstream` block, one worker each (Python uses one core per process), scraped individually or via Prometheus multiprocess mode. HTTP/2 to Parasail only once connection count is shown to hurt.
