# Speedboat Playground

A model playground for Parasail (Path 1) with an observability extension:
stream chat completions from `GET /v1/models` models, tune sampling params,
stop mid-stream, re-run with a changed system prompt and compare the two
answers, keep local history, and share a chat by URL. Every request carries a
request ID from the nginx edge through the BFF to upstream, and the BFF
exports Prometheus metrics with alert rules.

Read [`architecture-notes.md`](architecture-notes.md) first, then
[`NOTES.md`](NOTES.md).

## Run it

```bash
docker compose up --build
```

No `.env` is needed; compose defaults point the BFF at the bundled mock with
the mock's placeholder key and turn dev fault injection on.

| What | URL |
|---|---|
| Playground | http://localhost:8080 |
| Prometheus (targets, alerts, graphs) | http://localhost:9091 |
| Mock API Swagger | http://localhost:3001/docs |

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

### Try it

1. Pick a model, type a message, press Enter. Tokens stream in; the meta row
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
fires `UpstreamUnauthorized` within a few seconds.

## Develop

```bash
docker compose up -d mock                       # mock on :3001

cd bff
uv venv --python 3.12 && uv pip install -r requirements-dev.txt
BFF_ENABLE_FAULTS=true PROMETHEUS_PUBLIC_URL=http://localhost:9091 \
  .venv/bin/uvicorn app.main:create_app_from_env --factory --port 8000 --reload

cd web
pnpm install && pnpm dev                        # Vite on :5173, proxies /api to :8000
```

The BFF defaults to `PARASAIL_BASE_URL=http://localhost:3001` outside
compose. In dev mode it serves `/metrics` on host port 9464.

## Test

```bash
cd bff && .venv/bin/pytest -q
cd web && pnpm test && pnpm typecheck
./scripts/check-stream.sh     # with the stack up: SSE reaches the browser unbuffered through nginx

# alert rules (promtool from the pinned Prometheus image)
docker run --rm -v "$PWD/ops/prometheus:/etc/prometheus" --entrypoint promtool \
  prom/prometheus:v3.16.0 test rules /etc/prometheus/rules.test.yml
```

## Switch to the real Parasail API

Create `.env` next to `docker-compose.yml`:

```bash
PARASAIL_BASE_URL=https://api.parasail.io/api/v1/openai
PARASAIL_API_KEY=<your key>
BFF_ENABLE_FAULTS=false
```

Then `docker compose up --build`. The key stays in the BFF container's
environment; it is never sent to the browser or written to logs. Only
`GET /v1/models` and `POST /v1/chat/completions` are used, and both exist in
the real API. All variables are listed in [`.env.example`](.env.example).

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
                  catalog, error + SSE mapping), obs/ (logs, request ID, metrics, middleware,
                  dashboard link), errors.py (ApiError, ErrorType); tests/
ops/prometheus/   prometheus.yml, rules.yml (recording + alert rules), rules.test.yml (promtool)
mock/             vendored mock (one change, above)
scripts/          check-stream.sh
docs/superpowers/ design spec and implementation plan
```
