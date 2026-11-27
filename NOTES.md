# NOTES

## Path(s) chosen

Path 1, Model Playground. From the stretch list: compare after re-run (re-run
keeps the old answer as a variant; Compare shows v1 and v2 side by side with a
"what changed" header) and running cost (`≈` estimate while streaming, exact
from the final `usage` chunk).

## Total time spent

~2.5–3 hours (estimate). `TODO(candidate): confirm total time`

From git: design spec committed 2026-11-26 17:06 EST, last feature commit
18:50 EST, and docs plus clean-clone verification after that. The
brainstorming and planning conversation before 17:06 is not in git and is not
counted above.

## Production-shape extension I built

- **Observability.**
  - Request IDs: the client's `X-Request-ID` is kept if it is valid; otherwise nginx mints one. The ID is carried from the nginx edge through the BFF to upstream, appears on every JSON log line, and is returned in error envelopes and the UI.
  - Logs: JSON access logs from nginx and from the BFF, plus one `chat.stream_end` summary per stream (outcome, TTFT, duration, tokens, cost, error type, injected).
  - Metrics: Prometheus `/metrics` on an internal-only port, covering HTTP, upstream status, TTFT, stream duration, outcomes, tokens, cost and active streams.
  - Prometheus: recording rules, four alert rules, and a six-panel dashboard link in the app footer.
  - Fault injection (dev only): `X-Debug-Simulate` and `X-Debug-Drop-After`, plus a UI panel, so the error states and alerts can be exercised on demand.

## Production concerns I'd tackle next

- **Resilience (retry/backoff) first.** Today 429/5xx show a manual Retry. Next is pre-first-byte retry in the BFF with jittered backoff honoring `Retry-After`, a retry budget, and a visible "retrying" state. It is the failure users will hit most often on a rate-limited real key, and it is contained to the BFF.
- **Real user auth second.** The BFF is unauthenticated: anyone who can reach it spends the server's key. That makes it the biggest risk, but it is a gate on public deployment rather than a local-use problem, and it needs product decisions first (whose identity, which provider). OTel traces come after both; with this few hops, request IDs already correlate.

## Stack

- **Frontend:** React 19 + TypeScript. Vite is used only as the compiler/dev server. No state, query or CSS libraries: `useReducer` + Context and plain CSS custom properties. The one extra runtime dep is `react-markdown`. Share links use native `CompressionStream`.
- **Backend (if any beyond the mock):** Python 3.12 FastAPI BFF (httpx, `prometheus_client`) behind nginx. nginx serves the SPA, mints request IDs and proxies `/api` with SSE-safe settings. It is also where load balancing and `limit_req` would go at 10×.
- **DB:** None. Browser `localStorage`, versioned and capped at 50 chats.
- **Local run command:** `docker compose up --build`
- **Hosting / preview URL, if any:** None; local only.
- **Auth provider / approach:** The API key is held server-side in the BFF and never reaches the browser. There is no user auth yet (see above).
- **Observability tool (or stub):** Prometheus (in compose) + JSON logs on stdout. No Grafana: the dashboard is a multi-panel Prometheus graph link. No traces.

## AI tools used

`TODO(candidate): rewrite in your own words`

Claude Code, used heavily.

- **Design.** Claude Code drove the brainstorming, which produced the design spec (`docs/superpowers/specs/`), and wrote the task-by-task implementation plan (`docs/superpowers/plans/`). The stack, the extension and the scope were my decisions: React + TS, a Python BFF, nginx in front, Prometheus with alert rules, the Prometheus UI instead of Grafana, and the minimal-tech rule.
- **Implementation.** Code was written by per-task Claude Code subagents. Each task got a fresh reviewer subagent, and fix rounds ran until the review was clean. The review rounds caught real issues, including:
  - an SSE check that would have passed while nginx buffered the stream;
  - mid-stream read failures escaping as raw errors;
  - shallow localStorage validation that would crash on every load;
  - auto-scroll fighting the user;
  - share links with no decompression size cap.
- **Docs and verification.** This document and `architecture-notes.md` were drafted by Claude Code from the spec, the code and the review log. The clean-clone verification was also run by Claude Code.

## What I cut, and why

- **Automatic retry/backoff.** A naive loop is worse than a manual Retry, because retrying after the first byte double-spends. It is listed as the next thing to build.
- **User auth and server-side, tenant-aware history.** Each is a full extension on its own. History is browser-only, and the BFF must not be deployed publicly as-is.
- **Grafana, Alertmanager, OTel traces.** Prometheus's own UI and `/alerts` page show the same signals with two fewer services.
- **Two-model side-by-side.** Compare works on re-run variants of the same turn instead. That answers the user story "did my system-prompt change help?"
- **Component/DOM tests.** Vitest covers the pure logic: SSE parser, API client, reducer, persistence, share codec, cost, params. I chose not to add jsdom/testing-library under the minimal-tech rule. The UI was verified with scripted headless-browser runs instead.
- **A preview deploy.** The time went to the local path. Also, an unauthenticated key-holding proxy is not something to put on the internet.
- **A persistence `migrate` function.** There is only schema v1, so a version mismatch currently resets local history.

## What breaks at 10× / 100×

- **First thing that breaks:** The single shared upstream key. Every user shares its rate limit, and there is no per-user limit, so one heavy user turns into 429s for everyone. `UpstreamErrorRateHigh` would fire, but nothing prevents it.
- **Second:** The single BFF process. An async worker holds many concurrent streams fine, but adding uvicorn workers breaks the in-process Prometheus registry (it needs multiprocess mode). Scaling replicas behind nginx also needs an `upstream` block and DNS re-resolution: nginx resolves `app` once at startup. On the client, long transcripts re-render on every token delta.
- **What I'd do about it:**
  - Per-user identity and quotas, with nginx `limit_req` per user or IP.
  - App replicas, each a single worker scraped individually, behind an nginx `upstream` block.
  - Token deltas batched per animation frame.
  - At 100×: per-tenant keys, server-side history, and request-level spend caps.

## Anything you want a reviewer to know

Start with `README.md` → "Try it" and "Error drill". The fault panel makes every error state one click away.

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
  - After 12 drop-after-3 requests and six 503s, `StreamDropRateHigh` and `UpstreamErrorRateHigh` went pending, then firing about 2.5 minutes later.
- **Not exercised:** `pnpm dev` (the BFF dev-mode run was smoke-tested); the real API (no key used).

### Did not pass, or known gaps

- **`UpstreamUnauthorized` did not fire after a single simulated 401.** `increase()` ignores the first sample of a new label set, so the first-ever 401 is invisible. The same applies to the first 429/5xx of each status in the error-ratio rule. Fix: pre-initialize the `upstream_requests_total` label sets at startup.
- **The fault panel's 404 shows "Resource not found."**, not the model-not-found copy. The mock's simulated 404 uses the `{error}` envelope, while a real missing model uses `{detail:{error}}`, so the BFF maps it to the generic `not_found`, which has no friendly copy. A real unknown model maps correctly.
- **`StreamDropRateHigh` also matches `outcome="upstream_error"`, which the BFF never emits.** Harmless, but dead.
- **Access logs show HTTP 200 for streams that dropped mid-way.** Use `chat.stream_end.outcome` for stream health.
- **Smaller gaps:**
  - No React error boundary.
  - Faults reset on page reload.
  - `METRICS_PORT=""` crashes the BFF at startup (`0` disables metrics).
  - A failed catalog refresh is retried on every chat request (no negative cache).
  - The BFF's SSE parser buffer is unbounded.
  - Containers run as root.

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
