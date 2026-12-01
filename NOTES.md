# NOTES

## Path(s) chosen

Path 1, Model Playground. From the stretch list: compare after re-run (re-run
keeps the old answer as a variant; Compare shows v1 and v2 side by side with a
"what changed" header) and running cost (`≈` estimate while streaming, exact
from the final `usage` chunk).

## Total time spent

~2 h of build time from the first commit (17:06) to verification (~19:00 EST), plus the brainstorming/planning conversation before it — `TODO(candidate): confirm total time`

Auth and multi-tenancy extension (spec, 11 reviewed tasks, verification): `TODO(author): fill in`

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
  - First built on WorkOS with a local stand-in IdP (`dev-idp`); I replaced that with password sign-in to cut two moving parts (an IdP and JWT/refresh handling) I could not run for real. The WorkOS version is on branch `feat/auth-workos`.
  - Each org owns its Parasail key: pasted by an admin, AES-GCM encrypted, one active key per org, replace and revoke. No key means chat is blocked with `org_key_missing`; there is no platform-key fallback.
  - Tenant isolation in the BFF and in Postgres (RLS, `app_user` without `BYPASSRLS`).
  - Web: sign-in gate, identity header, API key panel, per-user history namespace.
  - Details in `architecture-notes.md` (Auth, Data model).

## Production concerns I'd tackle next

- **Resilience (retry/backoff) first:** the failure users hit most on a rate-limited key, and contained to the BFF. Today it is a manual Retry.
- **Auth hardening second:** login rate limiting, an invite flow, then an external IdP (SSO) for real customers; and quotas, because any member can spend the org's whole key. OTel traces after both. Details in `architecture-notes.md`.

## Stack

- **Frontend:** React 19 + TypeScript. Vite is used only as the compiler/dev server. No state, query or CSS libraries: `useReducer` + Context and plain CSS custom properties. The one extra runtime dep is `react-markdown`. Share links use native `CompressionStream`.
- **Backend (if any beyond the mock):** Python 3.12 FastAPI BFF (httpx, `prometheus_client`) behind nginx. nginx serves the SPA, mints request IDs and proxies `/api` with SSE-safe settings. It is also where load balancing and `limit_req` would go at 10×. Inside the BFF: `routes/` (HTTP only) → `chat/` (stream relay and telemetry) → `parasail/` (client, model catalog, error and SSE mapping), with `obs/` (logs, request IDs, metrics) as a leaf. The core modules don't import FastAPI.
- **DB:** Postgres 17 (`app_user` role, RLS) for orgs, users, memberships, sessions and encrypted org keys; plain SQL via `asyncpg`, numbered migrations, no ORM. Chat history stays in browser `localStorage`, namespaced per user, versioned and capped at 50 chats.
- **Local run command:** `docker compose up --build`
- **Hosting / preview URL, if any:** None; local only.
- **Auth provider / approach:** none external: email and password (scrypt), opaque session cookie, server-side session rows in Postgres. The Parasail key belongs to the org, is stored encrypted, and never reaches the browser.
- **Observability tool (or stub):** Prometheus (in compose) + JSON logs on stdout. No Grafana: the dashboard is a multi-panel Prometheus graph link. No traces.

## AI tools used

Claude Code, used heavily.

- **Design.** Claude Code drove the brainstorming, which produced the design spec (`docs/superpowers/specs/`), and wrote the task-by-task implementation plan (`docs/superpowers/plans/`). The stack, the extension and the scope were my decisions: React + TS, a Python BFF, nginx in front, Prometheus with alert rules, the Prometheus UI instead of Grafana, and the minimal-tech rule.
- **Implementation.** Code was written by per-task Claude Code subagents. Each task got a fresh reviewer subagent, and fix rounds ran until the review was clean. The review rounds caught real issues, including:
  - an SSE check that would have passed while nginx buffered the stream;
  - mid-stream read failures escaping as raw errors;
  - shallow localStorage validation that would crash on every load;
  - auto-scroll fighting the user;
  - share links with no decompression size cap.
- **Post-build review and refactor.** After the build I had Claude Code re-review `bff/app` for module boundaries, separation of concerns and DRY. That produced five refactor plans (`docs/superpowers/plans/2026-11-27-*`), run the same way: a subagent per task, a reviewer per task, a final whole-branch review. External behaviour stayed frozen. The pass also found real bugs:
  - a chat stream whose response failed before the first byte never closed its upstream connection and left `llm_active_streams` at +1;
  - `configure_logging()` re-enabled uvicorn's access log, so every request was logged twice (found while tailing logs).
- **Docs and verification.** This document and `architecture-notes.md` were drafted by Claude Code from the spec, the code and the review log. The clean-clone verification was also run by Claude Code.

`TODO(candidate): rewrite in your own words`

## What I cut, and why

- **Automatic retry/backoff.** A naive loop is worse than a manual Retry, because retrying after the first byte double-spends. It is listed as the next thing to build.
- **Server-side, tenant-aware chat history.** History is browser-only (per user). The RLS pattern is in place for it; the tables are not.
- **Validate-on-save.** `PUT /api/org/key` checks the key's format only; it does not call Parasail with it. A mistyped but well-formed key is accepted and fails at first use (as `org_key_rejected`).
- **`auth_events_total` metric** (login ok/failed). Logs carry the events (`auth.login`, `auth.login_failed` with a reason), but there is no counter or alert.
- **Login throttling and lockout.** Each attempt costs one scrypt hash, which slows guessing, but nothing caps attempts per account or IP.
- **Sign-up, invites, password reset.** Users exist only through the dev seed.
- **Auth hardening I know about and deferred:**
  - Two admins replacing the key at once: the loser gets a 500 (unique-index violation), not a 409.
  - No sweep of expired session rows; they are only deleted when touched.
  - One KEK, with `kek_version` stored per row but no rotation tooling; KMS would replace `keys/crypto.py`.
  - No per-user or per-org quota or rate limit.
- **Grafana, Alertmanager, OTel traces.** Prometheus's own UI and `/alerts` page show the same signals with two fewer services.
- **Two-model side-by-side.** Compare works on re-run variants of the same turn instead. That answers the user story "did my system-prompt change help?"
- **Component/DOM tests.** Vitest (`web/tests/`, mirroring `web/src/`) covers the pure logic: SSE parser, API client, reducer, persistence, share codec, cost, params. I chose not to add jsdom/testing-library under the minimal-tech rule. The UI was verified with scripted headless-browser runs instead.
- **A preview deploy.** The time went to the local path first.
- **A persistence `migrate` function.** There is only schema v1, so a version mismatch currently resets local history.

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
  - Token deltas batched per animation frame.
  - At 100×: server-side history, request-level spend caps, and a Postgres pool sized for session reads on every request.

## Railway deploy (declared, not yet applied)

- **Kept nginx** as the same-origin proxy: the session cookie is `SameSite=Lax` on `/api`, the BFF checks `Origin` against `APP_PUBLIC_URL`, and the SPA calls relative URLs. Railway cannot route by path across services, and separate domains would need CORS and weaker cookies.
- **IaC, not `railway.json`:** Config as Code is deprecated, so the deploy is `.railway/railway.ts` (`railway config plan` / `apply`). It has no keys for Dockerfile path or watch patterns, so each service's `rootDirectory` holds its Dockerfile and every push redeploys every service.
- **Trade-off (RLS):** Railway Postgres has no init scripts, so `migrate` creates `app_user` (NOBYPASSRLS) itself. That puts the superuser URL in the app's env, because `preDeploy` uses the service's variables. The app never connects with it.
- **Demo-only choices:** sign-in as seeded users with a public demo password (`demodemo`, shown on the sign-in page), the mock upstream, fault injection left on, and a public unauthenticated Prometheus with no volume.
- **Status:** not applied yet. The raw `${{...}}` references in `railway.ts` are unverified until the first `railway config plan`; pushing to GitHub and provisioning on Railway are still pending.

## Anything you want a reviewer to know

Start with `README.md` → "Try it" and "Error drill". The fault panel makes every error state one click away.

### Verification: password sign-in and multi-tenancy (2026-12-01, running stack, rebuilt)

`docker compose up --build -d` on the existing volume, so the forward migration ran on IdP-era data: `migrate` logged `applied migrations: ['002_password_login.sql']` and `seeded dev data`. `curl` through nginx plus headless Chromium (Playwright).

1. **alice (Acme admin):** `POST /api/auth/login` → 200 with her identity; `/api/auth/me` matches; chat streams on Acme's key. In the browser, a wrong password shows "Invalid email or password."; the right one opens the playground with "alice@acme.test" in the header. PASS.
2. **Refusals:** wrong password and unknown email → the same 401 `unauthenticated` "Invalid email or password."; nora (correct password, no org) → 403 `forbidden`; login with `Origin: http://evil.test` → 403. PASS.
3. **Roles and tenancy:** bob `PUT /api/org/key` → 403 "Admin access required."; carol's chat → 409 `org_key_missing`. PASS.
4. **Sign-out:** `POST /api/auth/logout` → 204, then `/api/auth/me` with the same cookie → 401. PASS.
5. **Logs:** `docker compose logs app` had zero matches for the demo password, `psk-mock-mockkey` and `sb_session=`. PASS.
6. **Tests:** BFF `pytest` 287 passed against the compose Postgres (no skips); web `vitest` 122 passed; `tsc --noEmit` and `vite build` clean.

Not verified here: the real Parasail API with an org key. RLS and key encryption are unchanged from the WorkOS version and covered by `tests/test_db_rls.py` and `tests/test_org_key_routes.py`.

### Verification (clean clone, 2026-11-26)

`git clone`, then `docker compose up -d --build` with no `.env`.

- **Automated checks:**
  - BFF `pytest`: 95 passed.
  - Web `vitest`: 96 passed; `tsc --noEmit` clean.
  - `scripts/check-stream.sh`: first SSE event at 0.10s, `[DONE]` at 2.15s through nginx.
- **Headless-browser golden path (20/20 checks):**
  - Tokens stream incrementally.
  - The meta row shows TTFT, tok/s, tokens, cost and the request ID.
  - Re-run creates v2; Compare shows two different replies with "system prompt changed".
  - Esc stops mid-stream and keeps the partial text.
  - History survives a reload.
  - A share link opens pre-filled in a new tab; a mangled link shows the invalid-link banner.
- **Fault drill:**
  - 429, 500, 503 and 401 each show their own copy and the request ID; Retry appears only when the error is retryable.
  - Drop-after-3 keeps the partial text, marks it Incomplete, and Retry works once faults are cleared.
  - An unknown model through nginx returns 404 `model_not_found` with the request ID.
- **Logs:**
  - One request ID greps to the nginx access line, the BFF `http.request` line and `chat.stream_end` with `outcome=upstream_dropped, injected=true`.
  - Stop produced `outcome=client_aborted`.
  - Zero matches for the mock key, `psk-`, `Authorization`, `Bearer` or any prompt text in the `web` and `app` logs.
- **Prometheus:**
  - The `bff` target is up and all six dashboard panels render with data.
  - After 12 drop-after-3 requests and six 503s, `StreamDropRateHigh` and `UpstreamErrorRateHigh` went pending, then firing after the rules' 2m `for`.
- **Not exercised:** `pnpm dev` (the BFF dev-mode run was smoke-tested); the real API (no key used).

### Re-verification after the BFF refactor (2026-11-27, running stack, app rebuilt)

- BFF `pytest`: 188 passed. Web `vitest`: 105 passed (13 files; 113 before cross-tab merge was removed); `tsc --noEmit` and `vite build` clean. `promtool test rules`: SUCCESS.
- `scripts/check-stream.sh`: first SSE event at 0.015s, `[DONE]` at 2.10s.
- One drop-after-3 request with a fixed request ID greps to exactly three lines: the nginx access line, `chat.stream_end` (`outcome=upstream_dropped`, `injected=true`, `chunks=3`), then `http.request`. No duplicate uvicorn access line.
- Zero matches in the `web` and `app` logs for `psk-`, `Authorization`, `Bearer` or a canary prompt string.
- Two simulated 401s return 502 each; `UpstreamUnauthorized` is firing within about 12 seconds.

### Re-verification after the final review fixes (2026-11-26, running stack, rebuilt)

- BFF `pytest`: 115 passed. Web `vitest`: 113 passed; `tsc --noEmit` and `vite build` clean. `promtool test rules ops/prometheus/rules.test.yml`: SUCCESS.
- `scripts/check-stream.sh`: first SSE event at 0.22s, `[DONE]` at 2.31s.
- Two simulated 401s: `UpstreamUnauthorized` firing about 3 seconds later.
- Three drop-after-3 requests: `StreamDropRateHigh` pending about 5 seconds later, firing about 2 minutes after that.
- `top_p: 0` returns 400 `top_p: Input should be greater than 0`; a body over nginx's 1 MB limit gets nginx's HTML 413, which the web client maps to `request_too_large` (unit-tested; not clicked through in the UI).

### Did not pass, or known gaps

- **Access logs show HTTP 200 for streams that dropped mid-way**, and for a stream whose client left while the headers were being sent. Use `chat.stream_end.outcome` for stream health.
- **Smaller gaps:**
  - No React error boundary.
  - Faults reset on page reload.
  - `METRICS_PORT=""` crashes the BFF at startup (`0` disables metrics).
  - A failed catalog refresh is retried on every chat request (no negative cache), and there is no refresh lock, so concurrent cold-start chats each fetch the model list.
  - A full upstream connection pool surfaces as `upstream_unreachable`, which hides that the limit is ours.
  - Log lines from libraries (uvicorn server errors, httpx) carry `request_id: null`; only `log_event` lines carry the ID.
  - The dashboard's six panels stack in one column without titles (Prometheus's query page).
  - The BFF's SSE parser buffer is unbounded.
  - Containers run as root.
  - No cross-tab sync: with two tabs open, each writes its whole state and the last write wins, so chats sent in the other tab are lost. Built once (a `storage`-event merge by `updatedAt`) and removed to keep the frontend small; with server-side history it becomes the server's job.

### Divergences between the mock and the real API

- **Three error envelopes.** `{error:{…}}` for simulated errors and 401; `{detail:{error:{…}}}` for 404 `model_not_found` and 400s; `{detail:[…]}` for 422 validation. The BFF normalizes all three into one shape. As a frontend partner, I'd push for one envelope.
- **429 has no `Retry-After`.** Clients cannot back off well without it.
- **`_simulate` only fails before the stream starts.** Mid-stream failure, the hard case for a streaming UI, cannot be simulated. This is why the BFF has its own `X-Debug-Drop-After`.
- **Simulated errors use `type: "simulated_error"` for every status**, so they don't match the shape of the real error for that status (e.g. a simulated 404 is not `model_not_found`).
- **The mock ignores `temperature`, `top_p`, `max_tokens`, `stop` and `seed`**, so the params panel has no visible effect against the mock. The UI notes this.
- **The canned reply is keyed on the last user message only.** Re-running after a system-prompt edit returns the same text. I changed the vendored mock to include the system prompt in the hash (see `README.md`).
- **A canned reply hardcodes `base_url="https://api.parasail.io/v1"`**, while the documented real base URL is `https://api.parasail.io/api/v1/openai`.
- **The real API's 401 is a short text body; the mock's is JSON.** The BFF maps 401/403 by status, not by body.
- **Streamed `usage` needs `stream_options.include_usage`.** The mock always sends `usage` in the final chunk. OpenAI-compatible servers generally send it only when `stream_options: {include_usage: true}` is set. The BFF always sets it so cost works against the real API.
- **The path brief says the mock adds 50–300ms to every request.** The latency middleware actually skips `/v1/chat/completions`; the stream has its own fixed ~180ms first-chunk delay.

## Feedback on this take-home (optional)

`TODO(candidate): optional`
