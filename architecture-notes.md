# Architecture notes

## At a glance

- **Path(s) shipped:** Model Playground(Path 1), the Observability extension, and a second extension: user auth with multi-tenant, org-owned Parasail keys.
- **Stack (frontend, backend, DB, hosting):** React + TypeScript SPA served by nginx. Python FastAPI BFF. Postgres 17 for orgs, users, sessions and encrypted org keys. Prometheus with alert rules for observability.
- **What's available via preview URL:** basic auth, **** 
- **Estimated production-readiness, 1–10:** **5.** It was 4, held down mainly by "no user identity". Auth and tenancy now exist: password sign-in with server-side sessions, org-owned keys encrypted at rest, per-org spend attribution in the logs, RLS under the key table. That is worth one point, not two, because: no login throttling and no sign-up or invite flow (users are seeded), no rate limiting or quotas (a member can still burn the org's key), no auto-retry, chat history is browser-only, one process, root containers, no TLS, no key rotation story beyond one KEK, a single-region Postgres with no backups, and the real Parasail API was never exercised.

## Architecture diagram

```mermaid
flowchart TB
  SPA["Browser: React SPA<br/>history in localStorage (per user)<br/>share link in the URL fragment<br/>sb_session cookie (HttpOnly)"]
  NG["nginx :8080<br/>static SPA, request ID at the edge<br/>JSON access log, proxy_buffering off"]
  subgraph BFF["app: FastAPI BFF :8000"]
    MW["ObservabilityMiddleware<br/>ErrorBoundaryMiddleware"]
    R["routes/<br/>auth, org key, models, chat, config, healthz<br/>SessionDep, AdminDep, OrgDbDep, OrgKeyDep"]
    AU["auth/ + keys/<br/>scrypt passwords, sessions<br/>AES-GCM key crypto"]
    CH["chat/<br/>ChatService, RelayStream, telemetry"]
    PS["parasail/<br/>ParasailClient, ModelCatalog<br/>error + SSE mapping"]
    OBS["obs/<br/>JSON logs, request ID, Metrics"]
  end
  UP[("Parasail API<br/>mock :3001 or real")]
  DB[("Postgres :5433<br/>orgs, users, memberships<br/>sessions, org_api_keys + RLS")]
  PROM["Prometheus :9091<br/>rules.yml, /graph, /alerts"]

  SPA -- "fetch + SSE, X-Request-ID" --> NG
  NG -- "/api/*" --> MW --> R
  R --> AU
  AU -- "asyncpg as app_user<br/>SET LOCAL app.org_id" --> DB
  R --> CH --> PS
  R --> PS
  PS -- "Bearer org key, X-Request-ID<br/>pooled httpx, max 100 conns" --> UP
  CH -. "stream_end log + metrics" .-> OBS
  PS -. "on_result hook" .-> OBS
  PROM -- "scrape :9464 every 5s (internal port)" --> OBS
```

Dependencies point one way: `routes → chat → parasail → errors`, with `obs` as a leaf they all report into; `routes` also use `auth/`, `keys/` and `db/`. `errors.py`, `parasail/` and `chat/stream.py` import no FastAPI, Starlette or Pydantic; a subprocess import test enforces it. The Parasail client no longer holds a key: callers pass the org's key per call. `ParasailClient` knows nothing about metrics or request context: `main.py` injects a result hook and a request-ID getter. Routes get services through typed `Depends` providers, never `app.state`.

## Auth

- **Identity:** email and password, held by the BFF. No external IdP: I first built a WorkOS flow with a local stand-in, and removed it because it added an IdP, JWT verification and refresh-token rotation that I could not run for real (that version is on branch `feat/auth-workos`). Passwords are hashed with scrypt from Python's standard library (`auth/passwords.py`: `n=2^14, r=8, p=1`, random salt, parameters stored in the hash so the cost can be raised later). Users are seeded by the migrate step: alice (Acme admin), bob (Acme member), carol (Globex admin), nora (no org, to see the refusal).
- **Login flow:** `POST /api/auth/login {email, password}` → Origin check → look up the user and membership → scrypt verify in a worker thread (CPU-bound, so it stays off the event loop) → insert a **server-side session row** → set an opaque cookie and return the identity. A wrong password and an unknown email get the same 401 "Invalid email or password.", and an unknown email is still checked against a dummy hash, so timing does not reveal which emails have accounts. A correct password with no org gets 403. Signing in again revokes the previous session row.
- **Token storage / refresh:** there are no tokens to refresh. The cookie `sb_session` is 32 random bytes; Postgres stores only its sha256, so a database dump yields no usable cookie. It is HttpOnly, `SameSite=Lax`, `Path=/api`, and `Secure` iff `COOKIE_SECURE` (off in compose because it is plain HTTP). Every request reads the session joined to `memberships`, so a role change applies on the next request and removing a user from the org ends their session. Session lifetime is 12h (`SESSION_TTL_S`); sign-out deletes the row.
- **What happens on 401:** no, expired or revoked session → 401 `unauthenticated`, and the web shows the sign-in screen. Upstream, a Parasail 401 with the org's key → 502 `org_key_rejected` (the admin must replace it), and a 403 → 403 `model_not_available` (key valid, model not allowed). Both are mapped by status, since the real 401 body is plain text.
- **Authorization:** FastAPI dependencies in `routes/deps.py`: `IdentityDep` (session → identity, or 401), `AdminDep` (403 `forbidden`), `OrgKeyDep` (decrypts the org's active key, or `org_key_missing`); org-scoped queries run in `org_tx`, a transaction that first sets `app.org_id`. Admins replace or revoke the key; members see its metadata. Every non-GET `/api` request must carry `Origin == APP_PUBLIC_URL`, otherwise 403: that, plus `SameSite=Lax` and a JSON-only API, is the CSRF defence.
- **Org-owned keys:** an admin pastes a `psk-…` key. The BFF checks its format only, encrypts it with AES-256-GCM (master key `KEY_ENCRYPTION_KEY`, AAD `org_id‖key_id`, `kek_version` stored per row), and keeps `prefix…last4` for display. One active key per org, enforced by a partial unique index; replacing revokes the old one in the same transaction. The plaintext is decrypted per request and never logged. No key → `org_key_missing` (409) blocks chat: there is no platform-key fallback, and `PARASAIL_API_KEY` is gone from the BFF. The model catalog is per key (cached per `key_id`, dropped on replace or revoke). `keys/crypto.py` is the one module to swap for KMS.
- **What I'd do differently in production:** login throttling per account and IP, an invite and password-reset flow, then SSO through an external IdP for customers who need it (the session layer stays: the IdP would only replace the password check). Also: validate a key against Parasail on save, per-user and per-org quotas, and a KMS-held KEK with a multi-version rotation story.

## Data model

- **Tenancy model (org → user → resource):** `org → user (via membership) → org_api_keys` today; the next resources (`chat → turn → variant`) hang off `org_id` the same way. One org per user, for now: `UNIQUE (user_id)` on `memberships` is the one constraint to drop for multi-org.
  ```sql
  orgs(id uuid pk, name, created_at)
  users(id uuid pk, email text unique, password_hash, created_at)
  memberships(org_id fk, user_id fk UNIQUE, role check in ('admin','member'), updated_at)
  sessions(id_hash bytea pk, user_id fk, org_id fk, expires_at, created_at)
  org_api_keys(id uuid pk, org_id fk, name, prefix, last_four,
               ciphertext, nonce, kek_version, created_by fk, created_at, revoked_at)
  CREATE UNIQUE INDEX org_api_keys_one_active_per_org ON org_api_keys (org_id) WHERE revoked_at IS NULL;

  ALTER TABLE org_api_keys ENABLE ROW LEVEL SECURITY;
  CREATE POLICY org_isolation ON org_api_keys
    USING      (org_id = NULLIF(current_setting('app.org_id', true), '')::uuid)
    WITH CHECK (org_id = NULLIF(current_setting('app.org_id', true), '')::uuid);
  ```
- **Isolation:** two layers. Every `OrgKeyService` statement carries `WHERE org_id = $1` with the session's `org_id` (a test runs it on an owner connection, where RLS does not apply, to prove it), and Postgres enforces it again: the app connects as `app_user` (no `BYPASSRLS`, not the table owner), and `org_tx` opens a transaction that does `SET LOCAL app.org_id` before any org-scoped query. With the setting unset, the `NULLIF` makes the policy match nothing, so a forgotten `org_tx` fails closed (zero rows) instead of erroring or leaking. `sessions` and the login tables sit outside RLS because they are read before an org is known. Migrations are numbered `.sql` files run by a tiny runner as the owner role (the `migrate` compose service); no ORM.
- **What lives in the browser vs the server:** Server: identity, sessions, org keys, and the model catalog (in memory). Browser: chat history, in one `localStorage` key namespaced by user id (`{version: 1, state: {chats, activeChatId}}`), capped at 50 chats, debounced writes, flushed on `pagehide`. Namespacing is what stops two users on one browser reading each other's history; the old un-namespaced key is dropped on the first signed-in load, because handing it to whoever signs in first would be the leak this fixes. One tab at a time: with two open, the last write wins. Each variant snapshots its `model`, `params` and `systemPrompt`, so Compare can say what changed. Share links carry the chat in the URL fragment, so prompts never reach server logs.
- **Migrations / schema-evolution story:** SQL: forward-only numbered files plus a `schema_migrations` table (`002_password_login.sql` moved the deployed IdP schema to passwords in place). Browser: deep validation on load drops corrupt chats; streaming variants load as stopped. A version mismatch resets state today; v2 needs a `migrate` step. Share payloads carry `v: 1`. The public error vocabulary is one `ErrorType` enum, pinned by a contract test, because `web/src/lib/errorCopy.ts` branches on it.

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
      P-->>A: 401, 403, 404, 429, 5xx or connect error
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

- **Logs:** JSON on stdout. nginx writes an access line with `request_id`. The BFF writes one `http.request` line per request (uvicorn's own access log is off) and one `chat.stream_end` per stream (outcome, TTFT, duration, chunks, tokens, cost, error type, injected, and now `org_id`, `user_id`, `key_id`, so spend attributes to a tenant). Those ids are log fields only, never metric labels. Session cookies, passwords and org keys are never logged; sign-in writes `auth.login` and `auth.login_failed` (with a reason, never the email or password). A valid client `X-Request-ID` is kept, otherwise the edge mints one; it is forwarded upstream and returned in every error. Message content is never logged.
- **Metrics:**
  | Layer | Metrics | Answers |
  | --- | --- | --- |
  | Edge (RED) | `bff_http_requests_total{route,method,status}`, `bff_http_request_duration_seconds{route}` | Is the BFF serving requests? |
  | Upstream | `upstream_requests_total{endpoint,status}`, `upstream_request_duration_seconds{endpoint}` | Is Parasail healthy, measured separately from the BFF? |
  | LLM | `llm_ttft_seconds`, `llm_stream_duration_seconds`, `llm_stream_outcomes_total{model,outcome}`, `llm_tokens_total`, `llm_cost_usd_total`, `llm_active_streams` | Are users getting answers? How fast? At what cost? |
- **Traces (if any):** request IDs for now.
- **What I'd alert on first:**
  - `UpstreamErrorRateHigh`: 5xx/429/transport errors above 5% for 2m.
  - `StreamDropRateHigh`: drops above 5% for 2m. A dropped stream still logs HTTP 200, so this alert is the only signal.
  - `TTFTp95High`: above 2s for 5m, raised as a ticket.
  - `UpstreamLatencyHigh`: Parasail's p95 time to chat response headers above 1.5s for 5m, a ticket. With `TTFTp95High` it says whose slowness it is: both firing points at Parasail, TTFT alone at the BFF or the wait for the first token.

## Tradeoffs I'd defend

1. Using Java/C#/Golang instead of Python. I chose python here, so it would be easier to argue and fast to develop this prototype, but for real workload concurrency model, CPU(json.loads), in-process prometheus are real pain.
2. **nginx in front of the BFF**, rather than FastAPI serving the SPA. For this take home to mimic more realistic architecture w/ streaming.
3. **The Prometheus:** as a metrics collector as quick and dirty solution to calculate metrics and counters, alerts. Alternative would be to write in-house tool, but why?
4. Chat module is separate from the Parasail client: One handles interfacing with API and another is streaming-related concerns of a chat. Can be reused in other places.

## What I'd build next

- **Resilience first:** Retry logic, circuit breakers, SSE heartbeats.
- **Scale:** HTTP/2(many streams per connection), graceful shutdown(close SSE streams).
- **Rate limiting:** per-org or per-api-key rate limit controls, gateway-level limits or redis counters(token bucket)
