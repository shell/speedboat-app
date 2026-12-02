# NOTES

## Path(s) chosen

Path 1 - model playground, plus picked Observability as the main extension. After some initial results and cleaning up generated code I generated an full on WorkOS/IDP integration, but quickly rolled back as I started to loose focus on main goals.

## Total time spent

~15-18 hours, of which around 4+ hours of waiting for Claude Code.

## Production-shape extension I built

- **Observability.**
  - Request IDs: the client's `X-Request-ID` is kept if it is valid; otherwise nginx mints one. The ID is carried from the nginx edge through the BFF to upstream, appears on every JSON log line, and is returned in error envelopes and the UI.
  - Logs: JSON access logs from nginx and from the BFF, plus one `chat.stream_end` summary per stream (outcome, TTFT, duration, tokens, cost, error type, injected).
  - Metrics: Prometheus `/metrics` on an internal-only port, covering HTTP, upstream status, TTFT, stream duration, outcomes, tokens, cost and active streams.
  - Prometheus: recording rules, six alert rules (including Parasail latency and spend), and two dashboard links in the app footer: service health and Parasail usage (per-model traffic, success, tokens/s, spend, cost per answer; Parasail's own response time).
  - Fault injection (dev only): `X-Debug-Simulate` and `X-Debug-Drop-After`, plus a UI panel, so the error states and alerts can be exercised on demand.
- **User auth and multi-tenant, org-owned keys** (second extension, added after the first was done).
  - Email and password sign-in. Passwords are hashed with scrypt from Python's standard library; users are seeded (no sign-up).
  - Server-side sessions in Postgres behind an opaque HttpOnly cookie. Only the cookie's SHA-256 is stored, and every request re-reads the membership, so a role change or removal applies on the next request.
  - Tenant isolation in the BFF and in Postgres (RLS, `app_user` without `BYPASSRLS`).
  - Web: sign-in gate, identity header, API key panel, per-user history namespace.

## Production concerns I'd tackle next

- **Resilience (retry/backoff) first:** the failure users hit most on a rate-limited key, and contained to the BFF. Today it is a manual Retry.
- **Auth hardening second:** login rate limiting, an invite flow, then an external IdP (SSO) for real customers; and quotas, because any member can spend the org's whole key. OTel traces after both. Details in `architecture-notes.md`.

## Stack

- **Frontend:** React 19 + TypeScript. Vite is used only as the compiler/dev server. No state, query or CSS libraries: `useReducer` + Context and plain CSS custom properties. The one extra runtime dep is `react-markdown`. Share links use native `CompressionStream`.
- **Backend:** Python 3.12 FastAPI BFF (httpx, `prometheus_client`) behind nginx. nginx serves the SPA, mints request IDs and proxies `/api` with SSE-safe settings. It is also where load balancing and `limit_req` would go at 10×. Inside the BFF: `routes/` (HTTP only) → `chat/` (stream relay and telemetry) → `parasail/` (client, model catalog, error and SSE mapping), with `obs/` (logs, request IDs, metrics) as a leaf. The core modules don't import FastAPI.
- **DB:** Postgres 17 (`app_user` role, RLS) for orgs, users, memberships, sessions and encrypted org keys; plain SQL via `asyncpg`, numbered migrations, no ORM. Chat history stays in browser `localStorage`, namespaced per user, versioned and capped at 50 chats.
- **Local run command:** `docker compose up --build`
- **Hosting / preview URL:** [https://speedboat.penk.in](https://speedboat.penk.in) (Railway)
- **Observability tool (or stub):** Prometheus (in compose) + JSON logs on stdout. No traces.

## AI tools used

Claude Code, was used heavily. 

It helped to understand the problem space and analyze trade-offs and somewhat-quickly iterate through code. With the speed though came complexity burden. I quickly found it's limits on the bigger projects. It produced code that was overly verbose and not really kind for a human eye. 

Generating more and more code for stretch goals without proper PR back with team members proven to lead in unexpected ways. 

I haven't even looked at the tests, as I treated them as extension of the *spec* for CC. In my expernece I have to rewrite or heavily modify tests in order to make them useful.

## What I cut, and why

- **Server-side, tenant-aware chat history.** History is browser-only (per user), as in Playground the steaks are low.
- **Grafana, Alertmanager, OTel traces.** Prometheus's own UI and `/alerts` page show the same signals with two fewer services.
- **Two-model side-by-side.** Compare works on re-run variants of the same turn instead. I focused less on the front-end part of this puzzle.
- **IDP/WorkOS.** As it is proven to complicate things a lot and loose a focus for 1 hour presentation.
- **Full-on Multi-tenancy**
- UI - was not a point of focus for me.

## What breaks at 10× / 100×

- **First thing that breaks:** One upstream key per org, shared by all its users. There is no per-user limit, so one heavy member turns into 429s for the whole org. `UpstreamErrorRateHigh` would fire, but nothing prevents it. Orgs are isolated from each other, which the old single key was not.
- **Second:** The single BFF process.
  - Python runs one event loop on one core per process, and the per-chunk SSE work (parse, count, re-send) is CPU.
  - The upstream pool is capped at 100 connections per process (`DEFAULT_LIMITS`). On HTTP/1.1 each open stream holds one, so stream 101 waits 5s and then fails as 504 `upstream_unreachable`.
  - Adding uvicorn workers breaks the in-process Prometheus registry (it needs multiprocess mode), and each worker gets its own pool and catalog.
  - Scaling replicas behind nginx needs an `upstream` block and DNS re-resolution: nginx already re-resolves `app` at runtime (variable `proxy_pass` plus a `resolver`), so replicas need only an upstream that returns several addresses.
  - On the client, long transcripts re-render on every token delta. Over plain HTTP/1.1 a browser holds 6 connections per origin, and each SSE stream pins one.
- **What I'd do about it:**
  - Per-user and per-org quotas (identity now exists), with nginx `limit_req` per user or IP.
  - TLS with HTTP/2 at nginx, which lifts the browser's 6-connection limit.
  - App replicas, each a single worker scraped individually, behind an nginx `upstream` block. A metric for pool waits, and a distinct error when the pool is full.
  - At 100×: server-side history, request-level spend caps, and a Postgres pool sized for session reads on every request.

## Feedback on this take-home (optional)

At first I assumed that using only 1 or 2 endpoints from API is 'easy'(I picked path-01). But when I started to orient myself around the problem space and think about trade-offs, I quickly realized that this problem is fractal. The longer you stare at a small requirement the bigger it gets.  
I also liked that there was a brand color guide, as I didn't want to deal with UI.

Thinking about what breaks at 10x/100x is very helpful.

I'm glad that I could use Claude Code in here, so I break through 'stare at blank page' and didn't have to deal with all the boilerplate code. Although I quickly realized that it turns me in to coachman, that has to guide the horse to a particular path.
