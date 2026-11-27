# Speedboat Playground

A model playground for Parasail (Path 1) with an observability extension:
stream chat completions from `GET /v1/models` models, tune sampling params,
stop mid-stream, re-run with a changed system prompt and compare the two
answers, keep local history, and share a chat by URL. Every request carries a
request ID from the nginx edge through the BFF to upstream, and the BFF
exports Prometheus metrics with alert rules. A second extension adds user
sign-in (WorkOS-shaped, with an offline stand-in) and multi-tenant,
org-owned Parasail keys stored encrypted in Postgres with row-level security.

Read [`architecture-notes.md`](architecture-notes.md) first, then
[`NOTES.md`](NOTES.md).

## Run it

```bash
docker compose up --build
```

No `.env` is needed; compose defaults point the BFF at the bundled mock and
the bundled dev identity provider, seed a demo database, and turn dev fault
injection on.

| What | URL |
|---|---|
| Playground | http://localhost:8080 |
| Prometheus (targets, alerts, graphs) | http://localhost:9091 |
| Mock API Swagger | http://localhost:3001/docs |
| Dev identity provider (sign-in picker) | http://localhost:8081 |
| Postgres (owner `speedboat`, app role `app_user`) | localhost:5433 |

The BFF (`app:8000`) and its metrics endpoint (`app:9464`) are internal to
the compose network. The browser only talks to nginx on `:8080`.

### Metrics dashboard

The footer "Metrics" link opens a six-panel Prometheus graph view: chat
requests/s by status, upstream error ratio, TTFT p50/p95, stream outcomes,
active streams, spend per minute. To print the same URL:

```bash
docker compose exec app python -m app.obs.dashboard
```

Alerts are on http://localhost:9091/alerts (no Alertmanager; they show
pending/firing there).

### Demo users

Sign in from the app; the dev identity provider shows a picker. These exist
only in `dev-idp/seed.json`.

| User | Org | Role | What you see |
|---|---|---|---|
| `alice@acme.test` | Acme | admin | Chat works on Acme's seeded key; can replace or revoke it |
| `bob@acme.test` | Acme | member | Chat works; the API key panel is read-only |
| `carol@globex.test` | Globex | admin | No key yet: empty model picker and a notice; add one to unlock chat |
| `nora@none.test` | none | n/a | Sign-in is refused: no organization |

Any well-formed key works with the mock, e.g. `psk-globex-test1`. History is
kept per user in the browser, so signing in as someone else shows their own.

### Auth walkthrough

1. Open http://localhost:8080 signed out: the sign-in screen. Sign in as
   alice, send a message, open "API key": `psk-mock-…kkey`, added by alice.
2. Sign out, sign in as bob. Chat works; "API key" is read-only. The server
   enforces it too: `PUT /api/org/key` with bob's session returns 403
   `forbidden`.
3. Sign out, sign in as carol. The model picker is empty with a "hasn't
   added a Parasail API key" notice. Click "Add key", paste
   `psk-globex-test1`: models load and chat streams. Alice's key is not visible.
4. Refresh: run `DEV_IDP_ACCESS_TTL=30 docker compose up -d dev-idp`, sign in
   and keep chatting past 30s; the session refreshes silently. Then
   `curl -X POST 'localhost:8081/dev/revoke?email=carol@globex.test'`: at the
   next expiry the app returns to the sign-in screen.
5. Key errors: with the fault panel (or `X-Debug-Simulate: 401`) a chat returns
   `org_key_rejected` and the `OrgKeyRejected` alert (a ticket) fires;
   `403` returns `model_not_available`.

Database check, as the unprivileged role: `docker compose exec db psql -U
app_user -d speedboat -c 'select count(*) from org_api_keys'` returns 0
(row-level security hides every row until a request sets its org).
`docker compose down -v` resets the database.

### Try it

1. Sign in (above), pick a model, type a message, press Enter. Tokens stream in; the meta row
   under the reply shows TTFT, tok/s, tokens, cost and the request ID.
2. Press Esc mid-stream to stop. The partial text is kept and marked Stopped.
3. Compare demo: choose `parasail-llama-3.1-70b-instruct`, open "System
   prompt", set it to `Be concise.`, send `Hello`. Change the system prompt to
   `Use bullets.` and press Cmd/Ctrl+Enter to re-run. Click Compare to see v1
   and v2 side by side with a "what changed" header.
4. Reload: history persists. Click Share, open the copied link in another
   tab: the chat opens pre-filled as a new local chat.

Shortcuts: Enter send, Shift+Enter newline, Esc stop, Cmd/Ctrl+Enter re-run
the last turn, `/` focus the composer.

### Error drill

Click "Fault injection" in the footer (shown only when
`BFF_ENABLE_FAULTS=true`). Pick a simulated upstream status (429, 500, 503,
401, 404) or "Drop after N chunks", then send. Faults stay on until you click
"Clear faults". Each error shows copy for that case, the request ID, and Retry
when the error is retryable. The same faults are available as headers:

```bash
curl -N localhost:8080/api/chat/completions \
  -H 'Content-Type: application/json' -H 'X-Debug-Drop-After: 3' \
  -d '{"model":"parasail-llama-3.1-8b-instruct","messages":[{"role":"user","content":"Hi"}]}'
```

`X-Debug-Simulate: <status>` maps to the mock's `?_simulate=`. Then follow
one request through the stack:

```bash
docker compose logs web app | grep <request-id>
```

You get the nginx access line, the BFF `http.request` line and one
`chat.stream_end` summary with the outcome. Send the drop-after-3 request
three times and `StreamDropRateHigh` goes pending within a few seconds, then
firing about 2 minutes later (the rule's `for: 2m`). A single simulated 401
returns `org_key_rejected` and fires `OrgKeyRejected` (a ticket, not a page)
within a few seconds. Fault and drill requests made with `curl` need a session:
add `-H 'Cookie: sb_session=<value>' -H 'Origin: http://localhost:8080'`
(the cookie is HttpOnly, so copy it from the browser's storage panel).

## Develop

```bash
docker compose up -d mock db dev-idp migrate    # mock :3001, Postgres :5433, dev IdP :8081

cd bff
uv venv --python 3.12 && uv pip install -r requirements-dev.txt
BFF_ENABLE_FAULTS=true PROMETHEUS_PUBLIC_URL=http://localhost:9091 \
DATABASE_URL=postgresql://app_user:app_user@localhost:5433/speedboat \
APP_PUBLIC_URL=http://localhost:5173 \
WORKOS_ISSUER=http://dev-idp:8081/user_management/client_dev \
  .venv/bin/uvicorn app.main:create_app_from_env --factory --port 8000 --reload

cd web
pnpm install && pnpm dev                        # Vite on :5173, proxies /api to :8000
```

The BFF defaults to `PARASAIL_BASE_URL=http://localhost:3001` outside
compose. Sign-in works from Vite too: `dev-idp` accepts the
`http://localhost:5173/api/auth/callback` redirect by default, and
`WORKOS_ISSUER` is set above because `dev-idp` signs tokens as
`http://dev-idp:8081/...` while a host BFF would otherwise derive
`http://localhost:8081/...`. In dev mode it serves `/metrics` on host port 9464.

## Test

```bash
docker compose up -d db                       # BFF tests use the compose Postgres (:5433)
cd bff && .venv/bin/pytest -q
cd web && pnpm test && pnpm typecheck
./scripts/check-stream.sh     # with the stack up: SSE reaches the browser unbuffered through nginx

# alert rules (promtool from the pinned Prometheus image)
docker run --rm -v "$PWD/ops/prometheus:/etc/prometheus" --entrypoint promtool \
  prom/prometheus:v3.16.0 test rules /etc/prometheus/rules.test.yml
```

## Switch to the real Parasail API

There is no platform key any more: each org's admin pastes its own key into
the app's "API key" panel. Create `.env` next to `docker-compose.yml`:

```bash
PARASAIL_BASE_URL=https://api.parasail.io/api/v1/openai
BFF_ENABLE_FAULTS=false
```

Then `docker compose up --build`, sign in as an admin and add a real key. It
is encrypted in Postgres (AES-GCM, master key `KEY_ENCRYPTION_KEY`), decrypted
per request and sent only to Parasail; it never reaches the browser or the
logs. Only `GET /v1/models` and `POST /v1/chat/completions` are used, and both
exist in the real API. The seeded Acme key (`psk-mock-mockkey`) is a dev seed
and will be rejected by the real API (`org_key_rejected`): replace it.

## Switch to real WorkOS

Not run: I had no WorkOS account, so this path is unverified. The BFF talks to
WorkOS through the same adapter it uses for `dev-idp`. Compose passes these
through to the BFF, so setting them in `.env` is the whole switch:
`WORKOS_API_BASE_URL=https://api.workos.com`, `WORKOS_AUTHORIZE_BASE_URL`
(the same URL), `WORKOS_CLIENT_ID`, `WORKOS_API_KEY`, `WORKOS_ISSUER`,
`APP_PUBLIC_URL`, `COOKIE_SECURE=true`, a fresh `KEY_ENCRYPTION_KEY`
(`openssl rand -base64 32`; `app` and `migrate` both read it, so seeding with a
custom key works on a fresh volume only: changing it after the first boot makes
existing keys undecryptable, and chat returns 500 until an admin re-enters the key) and `DEV_SEED=false`. Register `<APP_PUBLIC_URL>/api/auth/callback`
as a redirect URI in WorkOS. The BFF refuses to start with the dev master key
when `WORKOS_API_BASE_URL` starts with `https://`. All variables are listed in
[`.env.example`](.env.example).

## The deliberate mock change

`mock/` is a vendored copy of `speedboat-pub/backend` with one change: the
mock picks its canned reply from a hash of the last user message, so editing
the system prompt and re-running returned identical text and Compare looked
broken. The vendored `_pick_response` (`mock/mock-server/routes/chat.py`)
also hashes the system prompt. Nothing else in the mock is modified, and the
real API is unaffected.

## Layout

```
web/              React + TS SPA (Vite build): src/, tests/ (mirrors src/), nginx.conf, Dockerfile
bff/              FastAPI BFF: routes/ (HTTP only), chat/ (ChatService, RelayStream), parasail/ (client,
                  catalog, error + SSE mapping), auth/ (WorkOS client, JWT verify, sessions), keys/
                  (AES-GCM, org key service), db/ (pool, org_tx, migrations, dev seed), obs/ (logs,
                  request ID, metrics, middleware, dashboard link), errors.py (ApiError, ErrorType); tests/
dev-idp/          Dev-only WorkOS-shaped identity provider (seed users, JWKS); its README lists deltas from WorkOS
ops/postgres/     init.sql: creates the unprivileged app_user role and the test database
ops/prometheus/   prometheus.yml, rules.yml (recording + alert rules), rules.test.yml (promtool)
mock/             vendored mock (one change, above)
scripts/          check-stream.sh
docs/superpowers/ design spec and implementation plan
```
