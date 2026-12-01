# Railway Deploy Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Deploy the demo stack (web/nginx, app, Postgres, mock, dev-idp, Prometheus) to Railway behind one public HTTPS URL, keeping same-origin auth, RLS and encrypted keys intact.

**Architecture:** One Railway project is declared in `.railway/railway.ts` (Railway IaC). nginx stays the only public entry for the SPA and `/api`, and proxies to the BFF over `*.railway.internal`. Migrations and the seed run as the app's `preDeploy` and create the non-bypass `app_user` role themselves. A handful of small code changes make private listeners and the nginx upstream Railway-friendly without changing local compose.

**Tech Stack:** Railway IaC (`railway/iac`, `railway` CLI), nginx 1.27 official image (templates + `.envsh` hooks), FastAPI/uvicorn, asyncpg, prometheus_client, prom/prometheus v3.16.0, `gh`.

**Spec:** `docs/superpowers/specs/2026-12-01-railway-deploy-design.md`

## Global Constraints

- Local `docker compose up --build` with no `.env` must behave exactly as today (R10). Dockerfiles for `bff/`, `mock/` and `dev-idp/` are not changed. Railway overrides only their `start`.
- No secret value is committed, printed in tool output or logged: KEK, `APP_DB_PASSWORD`, `DEV_IDP_CLIENT_SECRET`, the Postgres URL.
- The app's runtime `DATABASE_URL` user is `app_user` (NOBYPASSRLS). Only `MIGRATE_DATABASE_URL` uses the superuser.
- uvicorn listeners bind `0.0.0.0` (uvicorn's `::` is IPv6-only; new environments are dual-stack); the metrics server binds `::` (dual-stack); nginx's resolver uses `ipv6=off`. Service names are exactly `web`, `app`, `postgres`, `mock`, `dev-idp`, `prometheus`, so the DNS names are `<name>.railway.internal`.
- Ports: web 80, app 8000 (+ metrics 9464), mock 3001, dev-idp 8081, prometheus 9090.
- GitHub repo is private. The deploy branch is `master`, the repo's only branch.
- Pushing to GitHub, creating the Railway project, and any `railway config apply` or variable set are outward-facing. Each needs the user's go-ahead.
- Leave the user's uncommitted edit in `architecture-notes.md` alone: stage files by path, never `git add -A`.

## Review Focus

1. **App comes up before Postgres has `app_user` on a fresh Railway DB.** `preDeploy` must create the role before migration 001's `GRANT … TO app_user`. Covered by Task 1's `test_ensure_app_role_creates_role_then_migrations_grant`.
2. **The dev KEK ships to a public HTTPS deploy because `KEY_ENCRYPTION_KEY` was not set.** Startup must fail. Covered by Task 1's `test_dev_kek_with_secure_cookie_fails_fast`.
3. **nginx boots while `app` is down or redeploying.** It must start and return 502, then recover without a restart. Covered by Task 2's compose smoke step.
4. **The seed runs on every deploy.** A second run must not add a second active key or membership. Covered by Task 1's `test_seed_dev_is_idempotent`.
5. **Local Docker without IPv6.** `listen [::]:80` must not crash nginx. Covered by Task 2's conditional listen and compose smoke step.

---

### Task 1: BFF deploy hooks (metrics bind address, role bootstrap, KEK guard, seed idempotency)

**Files:**
- Modify: `bff/app/settings.py` (add `metrics_addr`, add the guard)
- Modify: `bff/app/main.py:67` (pass `addr=settings.metrics_addr`)
- Modify: `bff/app/db/migrate.py` (add `ensure_app_role`, call it in `_run`)
- Test: `bff/tests/test_settings.py`
- Test (create): `bff/tests/test_db_migrate.py`, marked `db`

**Interfaces:**
- Produces: `Settings.metrics_addr: str` (env `METRICS_ADDR`, default `"0.0.0.0"`)
- Produces: `async def ensure_app_role(conn: asyncpg.Connection, password: str, role: str = "app_user") -> None`
- Produces: `_run()` calls `ensure_app_role` when env `APP_DB_PASSWORD` is non-empty, before `apply_migrations`
- Consumes: `apply_migrations`, `seed_dev` and `SecretCipher`, unchanged

- [ ] **Step 1: Write failing settings tests** in `bff/tests/test_settings.py`

```python
def test_metrics_addr_default_and_override():
    assert Settings.from_env({}).metrics_addr == "0.0.0.0"
    assert Settings.from_env({"METRICS_ADDR": "::"}).metrics_addr == "::"

def test_dev_kek_with_secure_cookie_fails_fast():
    with pytest.raises(ValueError, match="dev KEY_ENCRYPTION_KEY"):
        Settings.from_env({"COOKIE_SECURE": "true"})

def test_real_kek_with_secure_cookie_ok():
    key = base64.b64encode(b"k" * 32).decode()
    assert Settings.from_env({"COOKIE_SECURE": "true", "KEY_ENCRYPTION_KEY": key}).cookie_secure
```

- [ ] **Step 2: Write failing DB tests** in `bff/tests/test_db_migrate.py` (`pytestmark = pytest.mark.db`; reuse `owner_dsn` from `db_fixtures.py`)
  - `test_ensure_app_role_creates_login_nobypass_role`: on the test DB, use a unique role name `t_app_<hex>`, drop it in `finally`. Call it once, then assert `pg_roles` has `rolcanlogin = true`, `rolbypassrls = false`, `rolsuper = false`. A connection as that role with the password succeeds.
  - `test_ensure_app_role_is_idempotent_and_resets_password_and_bypass`:
    - call it, then `ALTER ROLE … BYPASSRLS`
    - call it again with a new password
    - assert `rolbypassrls = false`, and that only the new password connects
  - `test_ensure_app_role_creates_role_then_migrations_grant`:
    - in a fresh scratch database (create `speedboat_t_<hex>`, drop it after), with the role name `app_user` already existing cluster-wide (roles are global, so this only checks it does not raise), call `ensure_app_role(conn, pw)` then `apply_migrations(conn)`
    - assert `has_table_privilege('app_user', 'org_api_keys', 'SELECT')`
    - use the existing `app_user` password `app_user`, so other tests are unaffected
  - `test_seed_dev_is_idempotent`:
    - `apply_migrations`, then `seed_dev` twice with `SecretCipher(DEV_KEY_ENCRYPTION_KEY)` on a reset schema (use the existing reset helper in `db_fixtures.py`)
    - assert exactly 1 row in `org_api_keys WHERE revoked_at IS NULL`, and exactly 1 membership for `user_alice`

- [ ] **Step 3: Run the tests and see them fail**

Run: `cd bff && pytest tests/test_settings.py tests/test_db_migrate.py -v` with compose `db` up
Expected: FAIL. `metrics_addr` is missing, no ValueError is raised, `ensure_app_role` cannot be imported. The seed test may already pass, which is fine: it pins the behavior.

- [ ] **Step 4: Implement**
  - `settings.py`:
    - Add the field `metrics_addr: str = "0.0.0.0"`, read from `METRICS_ADDR` (empty → default).
    - Add the guard right after the existing one: `if settings.key_encryption_key == DEV_KEY_ENCRYPTION_KEY and settings.cookie_secure: raise ValueError("dev KEY_ENCRYPTION_KEY with COOKIE_SECURE")`.
  - `main.py`: `start_http_server(settings.metrics_port, addr=settings.metrics_addr, registry=registry)`.
  - `migrate.py` `ensure_app_role`:
    - DDL takes no bind params, so let the server quote the values: `stmt = await conn.fetchval("SELECT format('CREATE ROLE %I', $1::text)", role)` when `NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = $1)`.
    - Then always run `format('ALTER ROLE %I WITH LOGIN NOBYPASSRLS NOSUPERUSER PASSWORD %L', $1, $2)` and `format('GRANT USAGE ON SCHEMA public TO %I', $1)`.
    - Never print the statement.
  - `_run`: `if pw := os.environ.get("APP_DB_PASSWORD"): await ensure_app_role(conn, pw); print("ensured app role")`.

- [ ] **Step 5: Run the tests and see them pass**

Run: `cd bff && pytest -q` (db up)
Expected: all pass. The count is the previous 302 plus the new tests.

- [ ] **Step 6: Commit**

```bash
git add bff/app/settings.py bff/app/main.py bff/app/db/migrate.py bff/tests/test_settings.py bff/tests/test_db_migrate.py
git commit -m "feat(bff): Railway deploy hooks (METRICS_ADDR, app role bootstrap, dev-KEK guard with secure cookies)"
```

### Task 2: nginx upstream from env, runtime DNS, conditional IPv6 listen

**Files:**
- Move: `web/nginx.conf` → `web/nginx/default.conf.template`
- Create: `web/nginx/15-speedboat-env.envsh`
- Modify: `web/Dockerfile`

**Interfaces:**
- Produces: the image reads env `BFF_UPSTREAM` (default `app:8000`), `NGINX_RESOLVER` (default: the first `nameserver` in `/etc/resolv.conf`, bracketed if IPv6) and `NGINX_LISTEN_V6` (set by the hook).

- [ ] **Step 1: Template.**
  - Same content as today's `nginx.conf`, with three changes.
  - **`server` block:**
    - add `${NGINX_LISTEN_V6}` after `listen 80;`
    - add `resolver ${NGINX_RESOLVER} valid=10s;`
  - **`location /api/`:**
    - `set $bff http://${BFF_UPSTREAM};`
    - `proxy_pass $bff;` with no URI part, so the request path is passed through unchanged
  - Everything else (headers, buffering off, timeouts, cache rules, JSON log, request-id map) stays byte-for-byte.

- [ ] **Step 2: Hook `15-speedboat-env.envsh`.**
  - It is sourced by the image entrypoint before `20-envsubst-on-templates.sh`.
  - `export NGINX_RESOLVER` is the env value if set. Otherwise it is the first `nameserver` from `/etc/resolv.conf`, wrapped as `[addr]` when it contains `:`.
  - `export NGINX_LISTEN_V6="listen [::]:80;"` if `grep -q . /proc/net/if_inet6` succeeds (procfs files report size 0, so `-s` is always false), else `""`.
  - It must not `exit`, because it is sourced.

- [ ] **Step 3: Dockerfile**
  - `COPY nginx/default.conf.template /etc/nginx/templates/default.conf.template`
  - `COPY nginx/15-speedboat-env.envsh /docker-entrypoint.d/` (mode 0755)
  - `ENV BFF_UPSTREAM=app:8000`
  - Remove the old `COPY nginx.conf …`.

- [ ] **Step 4: Verify locally**

Run:
```bash
docker compose up -d --build
docker compose exec web cat /etc/nginx/conf.d/default.conf | grep -E 'resolver|proxy_pass|listen'
curl -s localhost:8080/api/config -o /dev/null -w '%{http_code}\n'
docker compose stop app && curl -s localhost:8080/api/config -o /dev/null -w '%{http_code}\n'
docker compose start app && sleep 8 && curl -s localhost:8080/api/config -o /dev/null -w '%{http_code}\n'
```
Expected:
- the rendered conf shows `resolver 127.0.0.11 valid=10s;`, `proxy_pass $bff;` and `listen 80;`
- the curls print `200`, then `502`, then `200`, with no nginx restart
- `docker compose ps web` stays `running` throughout
- in the browser at :8080, sign in as alice and see a chat stream

- [ ] **Step 5: Commit**

```bash
git add web/Dockerfile web/nginx/ web/nginx.conf   # stages the move
git commit -m "feat(web): nginx upstream from env with runtime DNS re-resolution"
```

### Task 3: Prometheus image for Railway

**Files:**
- Create: `ops/prometheus/Dockerfile`
- Create: `ops/prometheus/prometheus.railway.yml`

- [ ] **Step 1:**
  - `prometheus.railway.yml` is the same as `prometheus.yml`, except the target is `app.railway.internal:9464`.
  - The Dockerfile is `FROM prom/prometheus:v3.16.0`, with `COPY prometheus.railway.yml /etc/prometheus/prometheus.yml` and `COPY rules.yml /etc/prometheus/rules.yml`. It keeps the image's default CMD.
- [ ] **Step 2: Verify**

Run:
```bash
docker build -t sb-prom ops/prometheus
docker run --rm --entrypoint promtool sb-prom check config /etc/prometheus/prometheus.yml
docker run --rm -v "$PWD/ops/prometheus:/w" --entrypoint promtool sb-prom test rules /w/rules.test.yml
```
Expected: `SUCCESS` for the config and for the rules. The rule-test output ends with `SUCCESS`.
- [ ] **Step 3: Commit** `git add ops/prometheus/Dockerfile ops/prometheus/prometheus.railway.yml && git commit -m "feat(ops): Prometheus image for Railway"`

### Task 4: `.railway/railway.ts` and docs

**Files:**
- Create: `.railway/railway.ts`
- Modify: `README.md` (new section "Deploy to Railway")
- Modify: `.env.example` (`METRICS_ADDR`, `APP_DB_PASSWORD` notes)
- Modify: `NOTES.md` (the deploy decision, the IaC choice, the known trade-offs from spec R3 and R8)

**Interfaces:**
- Consumes: env names from Task 1 (`METRICS_ADDR`, `APP_DB_PASSWORD`) and Task 2 (`BFF_UPSTREAM`).

- [ ] **Step 1: Write `railway.ts`** with `defineRailway`, `project("speedboat", …)`, `postgres("postgres")`, and one `service()` per spec topology row.
  - **Source:** `source: github(REPO, { branch: "master", rootDirectory: <dir> })`. `REPO` is a constant set in Task 5.
  - **Start commands:**
    - app: `uvicorn app.main:create_app_from_env --factory --host 0.0.0.0 --port 8000 --no-access-log`
    - mock: `uvicorn main:app --host 0.0.0.0 --port 3001`
    - dev-idp: `uvicorn main:app --host 0.0.0.0 --port 8081`
    - web and prometheus: none (the image defaults)
  - **Healthchecks:** app and mock `/healthz`, dev-idp `/healthz`, web `/`, prometheus `/-/ready`.
  - **app:** `preDeploy: "python -m app.db.migrate"`.
  - **dev-idp:** `replicas: 1`.
  - **`env` values:** exactly as in spec R6 and R7, plus:
    - `PORT` per service
    - `METRICS_ADDR: "::"`, `METRICS_PORT: "9464"`
    - `PARASAIL_BASE_URL: "http://mock.railway.internal:3001"`
    - `DEV_SEED: "true"`, `BFF_ENABLE_FAULTS: "true"`
    - `MIGRATE_DATABASE_URL: db.env.DATABASE_URL`
    - `DATABASE_URL: "postgresql://app_user:${{APP_DB_PASSWORD}}@${{postgres.PGHOST}}:${{postgres.PGPORT}}/${{postgres.PGDATABASE}}"`
    - `KEY_ENCRYPTION_KEY: preserve()`, `APP_DB_PASSWORD: preserve()`, dev-idp `DEV_IDP_CLIENT_SECRET: preserve()`
    - web: `BFF_UPSTREAM: "app.railway.internal:8000"`
  - **Comments:** mark the reference strings that the spec lists as unverified.
- [ ] **Step 2: README "Deploy to Railway"**
  - prerequisites: `gh`, the `railway` CLI and the Railway GitHub app with access to the repo
  - one-time steps, in order: create the project, link, `railway config plan`, `apply`, set the three secrets (commands with `$(openssl …)` inline so values are never displayed), generate domains for `web`, `dev-idp` and `prometheus`, then redeploy
  - the variables table
  - the demo caveats from R8
  - the swap-to-real path from R9
- [ ] **Step 3: `.env.example` and NOTES updates** (short).
- [ ] **Step 4: Verify** `cd bff && pytest -q` and `cd web && pnpm test && pnpm exec tsc --noEmit` still pass (docs only, a sanity run).
- [ ] **Step 5: Commit** `git add .railway/railway.ts README.md .env.example NOTES.md && git commit -m "docs+deploy: Railway IaC and deploy runbook"`

### Task 5: Publish and provision (user-gated, run by the controller with the user)

- [ ] **Step 1 (ask first):** `gh repo create <name> --private --source . --remote origin --push`, then set `REPO` in `railway.ts`, commit, and push.
- [ ] **Step 2 (user):** `brew install railway`, `! railway login`, and install the Railway GitHub app for the repo.
- [ ] **Step 3:** `railway init -n speedboat` (or link an existing project), then `railway config plan` from the repo root.
  - Check the rendered values for `DATABASE_URL`, `APP_PUBLIC_URL`, `WORKOS_API_KEY` and `DEV_IDP_REDIRECT_URIS`.
  - If the references do not render, use the spec's fallback: set `DATABASE_URL` once with `railway variables` and make it `preserve()`.
- [ ] **Step 4 (ask first):** `railway config apply`. The first `app` deploy fails at pre-deploy until the secrets exist (expected).
- [ ] **Step 5:** generate domains for `web`, `dev-idp` and `prometheus` (`railway domain --service <name>` or the dashboard), before the secrets, so the last secrets deploy is the final one needed.
- [ ] **Step 6:** set the secrets, `dev-idp` first, then `app`. Redirect output to /dev/null so values never reach tool output:
  - `railway variables --service dev-idp --set "DEV_IDP_CLIENT_SECRET=$(openssl rand -hex 24)" >/dev/null`
  - `railway variables --service app --set "KEY_ENCRYPTION_KEY=$(openssl rand -base64 32)" --set "APP_DB_PASSWORD=$(openssl rand -hex 24)" >/dev/null`
  - No separate redeploy is needed. Note: `railway config plan` after secrets exist may render secret-bearing values (`DATABASE_URL`); inspect it in your own terminal and do not paste it anywhere.
- [ ] **Step 7: Verify on Railway**
  - **Golden path:**
    - the web URL shows the sign-in page
    - the dev-idp picker sends you back to `/api/auth/callback`, and the cookie is `Secure; HttpOnly`
    - alice: the chat streams incrementally
    - bob: the key panel is read-only
    - carol: `org_key_missing`, then paste a `psk-` key and models load
  - **Deploy:**
    - the app deploy log shows `ensured app role` and the migrations before start
    - a redeploy says `no new migrations`
    - the `app`, `mock` and `dev-idp` healthchecks pass on the first deploy after the secrets
  - **Database:**
    - in the Postgres console, `SELECT rolbypassrls FROM pg_roles WHERE rolname='app_user'` returns `f`
    - the `postgres` service has no public networking or TCP proxy (no `DATABASE_PUBLIC_URL`); remove it if present
    - the app connects as `app_user`: `select usename, count(*) from pg_stat_activity where datname = current_database() group by 1` shows `app_user` connections
  - **Prometheus:**
    - the target `app.railway.internal:9464` is UP and the rules are loaded
    - the footer Metrics link opens the Prometheus domain
  - **Logs:** `railway logs --service app | grep -E 'psk-|Bearer|sb_session='` finds nothing.
- [ ] **Step 8:** with the user's OK, put the URL in the "preview URL" line of `architecture-notes.md` (on top of their pending edit) and commit.
