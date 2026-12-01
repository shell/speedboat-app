# Railway deploy: requirements and design

**Date:** 2026-12-01
**Status:** draft, for review

## Why

Speedboat runs only through `docker compose up`, and `architecture-notes.md` says "Local only". Reviewers should be
able to open a URL and use the playground: sign in, chat, see per-org keys and metrics, all without cloning the repo.
We want that URL hosted on Railway.

**Success** means one public HTTPS URL that runs the same golden path the README walks through locally:
- sign in as alice, bob or carol
- chat streams token by token
- the org key panel works
- the metrics link opens Prometheus

The security properties that exist locally must not get weaker on Railway:
- the session cookie is HttpOnly and Secure
- the Origin/CSRF check holds
- RLS is enforced because the app connects as a non-bypass role
- keys are encrypted at rest with a real, non-dev master key

## Decisions (user)

| Topic | Decision |
|---|---|
| What runs | **Demo stack.** Mock Parasail, `dev-idp` and the seeded Acme/Globex orgs. Nothing real is spent. Switching to WorkOS and the real Parasail API later is a change of env vars only (R9). |
| Proxy | **Keep nginx** as the same-origin proxy (reasons below). |
| Source | **GitHub repo with autodeploy.** The repo has no remote today; a private GitHub repo will be created. |
| Prometheus | **Included**, with its own public, read-only domain. |

## Approaches considered for "SPA + /api on one origin"

Railway gives each service its own domain and cannot route by path between services. The app needs `/` and `/api` on
one origin, for three reasons:
- the `sb_session` cookie is `SameSite=Lax` with `Path=/api`
- the BFF rejects mutating requests whose `Origin` is not `APP_PUBLIC_URL`
- the SPA calls relative `/api/...` URLs

| Option | Trade-off | Verdict |
|---|---|---|
| **A. nginx in `web` proxies `/api` to `app` over private networking** | The config already exists. The BFF has no public domain. SSE buffering-off, the cache headers and the request-id normalization all carry over. Needs a runtime DNS resolver and an upstream taken from env. | **Chosen** |
| B. FastAPI serves the built SPA (one service) | Fewer services and no proxy hop. But it couples the front-end and back-end images, Python serves the assets, and the caching and request-id rules move into Python. Local compose would differ from production. | Rejected |
| C. Separate public domains for web and API | Needs CORS, `SameSite=None` cookies and a reworked CSRF check. Weakens the auth surface. | Rejected |

## Verified platform facts (Railway docs, read 2026-12-01)

| Fact | Source | Consequence |
|---|---|---|
| Private DNS is `<service>.railway.internal`. Environments created after 2025-10-16 are dual-stack IPv4/IPv6; older ones are IPv6-only. Private networking is available at runtime only, not during the build. | docs.railway.com/networking/private-networking/how-it-works | Bind uvicorn to `0.0.0.0`: uvicorn's `::` is IPv6-only (asyncio sets IPV6_V6ONLY), and Railway's edge and healthchecks are documented against IPv4. New environments are dual-stack, so private IPv4 works; a legacy IPv6-only environment would need a dual-stack bind. The metrics server stays on `::` (prometheus_client's `::` is dual-stack). No build step may call another service. |
| The internal DNS resolver address is **not documented**. | the same page | nginx reads its resolver from `/etc/resolv.conf` at container start instead of hard-coding one (R2). |
| **Config as Code (`railway.json`/`.toml`) is deprecated.** New services cannot use it, and existing files stop being read on 2027-01-01. Its replacement is **Infrastructure as Code**: one `.railway/railway.ts` per project, applied with `railway config plan` / `railway config apply`. | docs.railway.com/infrastructure-as-code | The deploy is declared in `.railway/railway.ts`. We write no `railway.json` files. |
| The IaC `service()` keys are `source: github(repo, {branch, rootDirectory})`, `start`, `preDeploy`, `healthcheck`, `healthcheckTimeout`, `replicas`, `env`, `domains`, `volumeMounts`. Databases come from `postgres(name)`, referenced as `db.env.DATABASE_URL`. Secrets kept outside the file use `preserve()`. **There is no key for the Dockerfile path, the builder or watch patterns. Generated `*.up.railway.app` domains are not part of the file.** | docs.railway.com/infrastructure-as-code/reference | Each service's `rootDirectory` points at a directory whose root holds its Dockerfile (Railway always builds a Dockerfile it finds). Generated domains are created once, with the CLI or dashboard. Every push redeploys every service (no watch patterns), which is acceptable for a demo. |
| `preDeploy` runs in a separate container with the service's variables and private network. "A failing command stops the deployment." | docs.railway.com/deployments/pre-deploy-command | Migrations and the seed run as the app's `preDeploy` and replace the compose `migrate` service. |
| The Postgres service exposes `DATABASE_URL`, `PGHOST`, `PGPORT`, `PGUSER`, `PGPASSWORD`, `PGDATABASE` to other services. Init scripts (`docker-entrypoint-initdb.d`) are not supported. | docs.railway.com/guides/postgresql | `ops/postgres/init.sql` will not run, so the migrate step must create `app_user` itself (R3). |
| A generated domain's target port is auto-detected when the app listens on a single port, and can be edited. | docs.railway.com/networking/domains/working-with-domains | `web`, `dev-idp` and `prometheus` each listen on one port. We still set `PORT` on every service so the value is explicit. |
| The edge closes HTTP requests after **5 minutes with no data** and after **15 minutes** in total. It sets `X-Real-IP`, `X-Forwarded-Proto: https` and `X-Railway-Request-Id`, but not `X-Forwarded-For`. | docs.railway.com/networking/public-networking/specs-and-limits | Chat streams send tokens continuously, so these limits are fine for the demo. nginx's `proxy_read_timeout 300s` already fits under them. The BFF does not use the client IP. |

## Topology

One Railway project, `speedboat`, with one environment, `production`.

| Service | Root dir | Public | Listens | Role |
|---|---|---|---|---|
| `web` | `web/` | **yes** (the demo URL) | `:80` (v4, and v6 when available) | nginx serves the SPA and proxies `/api/` to `app.railway.internal:8000` |
| `app` | `bff/` | no | `0.0.0.0:8000` HTTP, `[::]:9464` metrics (dual-stack) | FastAPI BFF. `preDeploy` runs migrations and the seed. Healthcheck `/healthz` |
| `postgres` | Railway Postgres | no | — | Volume-backed. The app connects as `app_user` |
| `mock` | `mock/` | no | `0.0.0.0:3001` | The Parasail mock |
| `dev-idp` | `dev-idp/` | **yes** (the browser opens its authorize/picker page) | `0.0.0.0:8081` | A WorkOS-shaped IdP. **Exactly 1 replica**, because its signing keys and refresh tokens live in memory |
| `prometheus` | `ops/prometheus/` | yes (read-only UI) | `:9090` | Scrapes `app.railway.internal:9464` and evaluates `rules.yml` |

```
browser ──https──▶ web (nginx) ──/api──▶ app.railway.internal:8000 ──▶ mock.railway.internal:3001
   │                                        ├──▶ postgres (as app_user)
   └──https──▶ dev-idp (authorize page)     └──▶ dev-idp.railway.internal:8081 (token exchange, JWKS)
browser ──https──▶ prometheus ──scrape──▶ app.railway.internal:9464
```

## Requirements

**R1 Same origin, private BFF.**
- The browser talks to `https://<web domain>` for the SPA and `/api`. Its only other targets are dev-idp's authorize page and the Prometheus UI.
- `app`, `mock` and `postgres` have no public domain.

**R2 Private-network reachability.**
- `app`, `mock` and `dev-idp` run uvicorn with `--host 0.0.0.0` (uvicorn's `::` is IPv6-only; new environments are dual-stack, so private IPv4 works; legacy IPv6-only environments would need a dual-stack bind), set through the `start` key in `railway.ts`. The Dockerfiles and compose are unchanged.
- The BFF metrics server gets a new `METRICS_ADDR` setting (default `0.0.0.0`, `::` on Railway), passed to `start_http_server(addr=…)`.
- nginx re-resolves the upstream at runtime (the `resolver` line uses `ipv6=off`, so only A records are used):
  - The upstream lives in a variable: `set $bff http://${BFF_UPSTREAM}; proxy_pass $bff;`.
  - The resolver is read from `/etc/resolv.conf` at container start, unless `NGINX_RESOLVER` is set.
  - nginx therefore starts while `app` is down, and follows `app` to its new address after a redeploy.
- nginx also listens on `[::]:80`, but only when the container has IPv6, so local Docker keeps working.

**R3 RLS holds in production.**
- The app's `DATABASE_URL` user is `app_user`, which has `NOBYPASSRLS` and does not own any tables. It is never the template's `postgres` superuser, because a superuser bypasses RLS.
- The migrate step runs `ensure_app_role(conn, password)` before migrations whenever `APP_DB_PASSWORD` is set. It is idempotent:
  - it creates the role if it is missing
  - it always sets `LOGIN NOBYPASSRLS` and the password
  - it grants `USAGE` on schema `public`
- Locally nothing changes: `init.sql` still creates the role and `APP_DB_PASSWORD` stays unset.
- **Known trade-off:** `preDeploy` runs with the app service's variables, so the superuser URL (`MIGRATE_DATABASE_URL`) sits in the app's env, although the app never connects with it.
  - RLS here guards against application bugs (a query missing its org predicate), not against a compromised process.
  - A separate migrate service would remove this, but Railway has no "run before app" ordering between services.

**R4 Migrations before traffic.**
- The app's `preDeploy` is `python -m app.db.migrate`, with:
  - `MIGRATE_DATABASE_URL` set to the Postgres `DATABASE_URL`
  - `APP_DB_PASSWORD`
  - `DEV_SEED=true`
  - `KEY_ENCRYPTION_KEY`
- A failure stops the deploy, and the previous deployment keeps serving.
- The seed runs on every deploy, so it must be idempotent. It already returns early when Acme has an active key and upserts its users and orgs; a test pins this.

**R5 Secrets.**
- Never committed or echoed. Declared as `preserve()` in `railway.ts`, set once with `railway variables`.
- `app.KEY_ENCRYPTION_KEY`: `openssl rand -base64 32`.
- `app.APP_DB_PASSWORD`: `openssl rand -hex 24`. Hex, so it is safe inside a URL.
- `dev-idp.DEV_IDP_CLIENT_SECRET`: `openssl rand -hex 24`. The app's `WORKOS_API_KEY` references it.
- New guard: `Settings.from_env` refuses the built-in dev KEK when `COOKIE_SECURE` is true.
  - Today the guard fires only for an `https://` IdP base, and on Railway the IdP base is private `http://`.
  - The guard makes a forgotten KEK fail the deploy instead of shipping.

**R6 Auth wiring (app unless noted).**

| Variable | Value |
|---|---|
| `APP_PUBLIC_URL` | `https://${{web.RAILWAY_PUBLIC_DOMAIN}}` |
| `COOKIE_SECURE` | `true` |
| `WORKOS_API_BASE_URL` | `http://dev-idp.railway.internal:8081` |
| `WORKOS_AUTHORIZE_BASE_URL` | `https://${{dev-idp.RAILWAY_PUBLIC_DOMAIN}}` |
| `WORKOS_CLIENT_ID` | `client_dev` |
| `WORKOS_API_KEY` | `${{dev-idp.DEV_IDP_CLIENT_SECRET}}` |
| `dev-idp.DEV_IDP_ISSUER` | `http://dev-idp.railway.internal:8081/user_management/client_dev`. This equals the issuer the BFF derives, so `WORKOS_ISSUER` stays empty. |
| `dev-idp.DEV_IDP_REDIRECT_URIS` | `https://${{web.RAILWAY_PUBLIC_DOMAIN}}/api/auth/callback` |

**R7 Observability.**
- `ops/prometheus/Dockerfile` (`prom/prometheus:v3.16.0`) bakes in `prometheus.railway.yml` (target `app.railway.internal:9464`) and the existing `rules.yml`. Compose keeps mounting `ops/prometheus/` with its own `prometheus.yml`.
- The app's `PROMETHEUS_PUBLIC_URL` is `https://${{prometheus.RAILWAY_PUBLIC_DOMAIN}}`.
- Prometheus is public with no auth and no volume. That is a demo-only choice: its labels carry no org, user or key ids, and its history resets on redeploy.
- nginx and the BFF already log JSON to stdout, and Railway's log viewer shows it.

**R8 Demo behavior (intentional, documented in the README).**
- Anyone can sign in as alice, bob or carol.
- The mock spends nothing.
- `BFF_ENABLE_FAULTS=true` stays on as part of the observability showcase.
- A dev-idp redeploy rotates its JWKS and forgets its refresh tokens. Live sessions then fail their next revalidation, and users have to sign in again.

**R9 Swap path to real.** Going real changes env vars only:
- set `WORKOS_*` to the WorkOS values
- set `PARASAIL_BASE_URL` to the real API
- set `DEV_SEED=false` and `BFF_ENABLE_FAULTS=false`
- remove the `mock` and `dev-idp` services from `railway.ts`

The existing https guards in `settings.py` then apply.

**R10 Local stays green.**
- `docker compose up --build` with no `.env` behaves as before.
- pytest (with the db up), vitest, tsc and `promtool test rules` pass.

## Non-goals

- a custom domain
- more than one app replica
- backups or PITR beyond Railway defaults
- PR or preview environments
- rate limiting
- auth in front of Prometheus
- CI-driven `railway config apply` (applied by hand for now)

## Left to the builder

- exact file layout of the nginx template and the entrypoint hook
- test names
- README wording

## Unverified until first apply

- **Whether `railway.ts` accepts raw `${{service.VAR}}` reference strings and template literals that build on `db.env.*`.**
  - The docs show only `db.env.DATABASE_URL` and `api.env.RAILWAY_PRIVATE_DOMAIN`.
  - `railway config plan` shows the rendered values before anything is applied.
  - Fallback: set the app's `DATABASE_URL` once with `railway variables` and mark it `preserve()`.
- **Whether a service whose `rootDirectory` holds a Dockerfile builds it without an explicit path.** The docs say Railway "will always build with a Dockerfile if it finds one".
