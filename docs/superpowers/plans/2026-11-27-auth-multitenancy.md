# Auth + Org-Owned API Keys Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Users sign in through a WorkOS-shaped IdP; each user belongs to one org; each org owns an encrypted Parasail key that every chat and model list uses; tenants are isolated in the BFF and by Postgres RLS.

**Architecture:** A new `dev-idp` service mirrors the WorkOS User Management endpoints so `docker compose up` stays offline; flipping `WORKOS_API_BASE_URL` points the BFF at real WorkOS. The BFF keeps server-side sessions in Postgres (opaque HttpOnly cookie, refresh token encrypted, revalidated under a row lock), resolves `session → identity → org key` per request, and passes the key into `ParasailClient` per call. Org-scoped rows are read inside a transaction that sets `app.org_id` for RLS.

**Tech Stack:** FastAPI, httpx, asyncpg, PyJWT[crypto] (+ `cryptography` AES-GCM), Postgres 17, React 19 + TS (no new web deps), Vitest, pytest.

**Spec:** `docs/superpowers/specs/2026-11-27-auth-multitenancy-design.md`

## Global Constraints

- Postgres image `postgres:17-alpine` (pin the exact patch tag at install time); new BFF deps only `asyncpg`, `pyjwt[crypto]` (pin the current release with `==`); no new web deps.
- `docker compose up --build` works with no `.env`; every new setting has a compose default.
- IdP tokens, refresh tokens, cookie values and key secrets never reach the browser, logs, or metric labels. `org_id`/`user_id`/`key_id` go on log lines only, never metric labels.
- One org per user: `memberships.user_id` is `UNIQUE`.
- One active key per org: partial unique index on `org_api_keys(org_id) WHERE revoked_at IS NULL`.
- Cookie `sb_session`: `HttpOnly; SameSite=Lax; Path=/api`; `Secure` iff `COOKIE_SECURE`.
- Mutating `/api` requests (POST/PUT/PATCH/DELETE) require `Origin == APP_PUBLIC_URL`, else 403 `forbidden`.
- Key format regex (same as the mock): `^psk-[A-Za-z0-9_]+-[A-Za-z0-9_]+$`.
- New public `ErrorType`s: `unauthenticated` 401, `forbidden` 403, `org_key_missing` 409, `org_key_rejected` 502, `model_not_available` 403, `auth_unavailable` 503 (retryable). `upstream_unauthorized` is removed. All but `auth_unavailable` are not retryable.
- Seeded demo identities: Acme (`alice@acme.test` admin, `bob@acme.test` member) with key `psk-mock-mockkey`; Globex (`carol@globex.test` admin) with no key.
- Branch: confirm with the user before the first commit (`feat/auth` off `feat/playground` proposed).

## Review Focus

1. A forged, expired, or deleted-session cookie, or a garbage cookie value → 401 `unauthenticated` JSON envelope, never a 500 (Task 6).
2. The callback hit with a missing/mismatched `state`, a reused `code` (back button), or a user with no org → redirect to `/?auth_error=<reason>` and a sign-in screen message, never a 500 or a half-made session (Task 7).
3. The IdP is unreachable during revalidation → 503 `auth_unavailable` (retryable), and the session is kept so the next request can retry (Task 6).
4. A pasted key with surrounding whitespace or a trailing newline → trimmed before the format check; a wrong-format key → 400 `invalid_request` naming the expected format; the secret never appears in the error (Task 8).
5. Two users of different orgs in one browser (sign out as alice, sign in as carol) → carol sees none of alice's chats, and nothing of Acme's from `/api/org/key` or `/api/models` (Tasks 8, 9).

---

### Task 1: dev-idp service (WorkOS-shaped)

**Files:**
- Create: `dev-idp/main.py`, `dev-idp/seed.json`, `dev-idp/requirements.txt`, `dev-idp/Dockerfile`, `dev-idp/README.md`, `dev-idp/tests/test_dev_idp.py`
- Modify: `docker-compose.yml` (add `dev-idp`, host port `8081:8081`, healthcheck on `/healthz`)

**Interfaces:**
- Produces (HTTP, WorkOS shape — Step 1 confirms each against the WorkOS docs and records the source URLs and any deltas in `dev-idp/README.md`):
  - `GET /user_management/authorize?client_id&redirect_uri&response_type=code&state&provider=authkit` → HTML user picker; picking → `302 {redirect_uri}?code=…&state=…`. `redirect_uri` must be in `DEV_IDP_REDIRECT_URIS` (comma list, default `http://localhost:8080/api/auth/callback`), else 400.
  - `POST /user_management/authenticate` JSON `{client_id, client_secret, grant_type: "authorization_code", code}` or `{…, grant_type: "refresh_token", refresh_token}` → `200 {user:{id,email,first_name,last_name}, organization_id, access_token, refresh_token}`; bad/used code or refresh token → `400 {"error":"invalid_grant", "error_description":…}`; wrong `client_secret` → 401.
  - `GET /organizations/{id}` with `Authorization: Bearer <client_secret>` → `{id, name}`.
  - `GET /sso/jwks/{client_id}` → JWKS (RSA keypair generated at startup, `kid` set).
  - `POST /dev/revoke?email=` (dev only) → revoke that user's refresh tokens.
  - `GET /healthz`.
- Access token: RS256, claims `{iss, sub, sid, org_id, role, exp, iat}`, `iss = {DEV_IDP_ISSUER}` (default `http://dev-idp:8081/user_management/client_dev`, matching the WorkOS issuer format confirmed in Step 1), TTL `DEV_IDP_ACCESS_TTL` seconds (default 300). Refresh tokens are opaque, single-use, rotated on every refresh.
- Env: `DEV_IDP_CLIENT_ID` (default `client_dev`), `DEV_IDP_CLIENT_SECRET` (default `sk_dev_secret`).
- Seed: orgs `org_acme` "Acme", `org_globex` "Globex"; users `user_alice` (org_acme, admin), `user_bob` (org_acme, member), `user_carol` (org_globex, admin), `user_nora` (`nora@none.test`, no org: authenticate returns `organization_id: null`).

- [ ] **Step 1: Confirm the WorkOS contract.** Read the WorkOS docs for the authorize URL, `authenticate` (code + refresh), access-token claims and issuer, JWKS URL, and Get Organization. Write the endpoints, fields and issuer format into `dev-idp/README.md` with links. If WorkOS differs from the Interfaces above, follow WorkOS and update this plan's Interfaces before continuing.
- [ ] **Step 2: Write failing tests** in `dev-idp/tests/test_dev_idp.py`:
  - `test_authorize_rejects_unknown_redirect_uri` → 400.
  - `test_code_flow_returns_tokens_with_org_claims`: pick alice → follow 302 → parse `code` → authenticate → `organization_id == "org_acme"`; decode the access token with the JWKS key → `org_id == "org_acme"`, `role == "admin"`, `sub == "user_alice"`, `exp - iat == 300`.
  - `test_code_is_single_use` → second authenticate with the same code → 400 `invalid_grant`.
  - `test_refresh_rotates_and_old_token_fails`.
  - `test_dev_revoke_kills_refresh` → after `/dev/revoke?email=carol@globex.test`, refresh → 400 `invalid_grant`.
  - `test_user_without_org_gets_null_organization`.
  - `test_get_organization_requires_secret` (401 without, `{"id":"org_acme","name":"Acme"}` with).
- [ ] **Step 3: Run** `cd dev-idp && python -m pytest -q` → FAIL (no app).
- [ ] **Step 4: Implement `dev-idp/main.py`** (FastAPI app `app`, in-memory dicts for codes / refresh tokens, codes expire after 60s). Dockerfile mirrors `bff/Dockerfile` (python:3.12-slim, uvicorn on 8081).
- [ ] **Step 5: Run** the tests → PASS; `docker compose up --build dev-idp` → `curl localhost:8081/healthz` returns 200.
- [ ] **Step 6: Commit** `feat(dev-idp): WorkOS-shaped local IdP for offline auth`.

### Task 2: Postgres, roles, migrations, RLS

**Files:**
- Create: `ops/postgres/init.sql`, `bff/app/db/__init__.py`, `bff/app/db/pool.py`, `bff/app/db/migrate.py`, `bff/app/db/migrations/001_tenancy.sql`, `bff/tests/db_fixtures.py`, `bff/tests/test_db_rls.py`
- Modify: `docker-compose.yml` (add `db` + `migrate`), `bff/requirements.txt` (+`asyncpg`), `bff/tests/conftest.py` (import the db fixtures), `bff/pytest.ini` (register marker `db`)

**Interfaces:**
- `ops/postgres/init.sql` (mounted to `/docker-entrypoint-initdb.d/`): creates role `app_user` (password `app_user`, LOGIN, NOBYPASSRLS) and database `speedboat_test`; owner role/db come from `POSTGRES_USER=speedboat`, `POSTGRES_DB=speedboat`.
- `db` service: `postgres:17-alpine`, host port `5433:5432` (for tests), healthcheck `pg_isready -U speedboat`.
- `migrate` service: built from `./bff`, `command: python -m app.db.migrate`, env `MIGRATE_DATABASE_URL=postgresql://speedboat:speedboat@db:5432/speedboat`, `DEV_SEED=${DEV_SEED:-true}`; depends on `db` healthy.
- `async def apply_migrations(conn: asyncpg.Connection) -> list[str]` in `migrate.py`: applies `migrations/NNN_*.sql` in name order not yet in `schema_migrations(name text pk, applied_at timestamptz)`, each in its own transaction; returns the names applied. `main()` connects with `MIGRATE_DATABASE_URL`, applies, then calls `seed_dev(conn, kek)` (Task 8) when `DEV_SEED=true`.
- `001_tenancy.sql`: tables and the indexes exactly as in the spec's Postgres section (`gen_random_uuid()` defaults); `ALTER TABLE org_api_keys ENABLE ROW LEVEL SECURITY`; policy `org_isolation` `USING (org_id = current_setting('app.org_id', true)::uuid) WITH CHECK (same)`; `GRANT SELECT, INSERT, UPDATE, DELETE` on all five tables to `app_user`.
- `pool.py`:
  - `async def create_pool(dsn: str) -> asyncpg.Pool`
  - `@asynccontextmanager async def org_tx(pool: asyncpg.Pool, org_id: UUID) -> AsyncIterator[asyncpg.Connection]`: acquire, start a transaction, `SELECT set_config('app.org_id', $1, true)` with `str(org_id)`, yield.
- Test fixtures (`db_fixtures.py`): `owner_dsn` from `TEST_DATABASE_URL` (default `postgresql://speedboat:speedboat@localhost:5433/speedboat_test`), `app_dsn` from `TEST_APP_DATABASE_URL` (default `postgresql://app_user:app_user@localhost:5433/speedboat_test`). Fixture `migrated_db` (session scope): as owner, `DROP SCHEMA public CASCADE; CREATE SCHEMA public; GRANT USAGE ON SCHEMA public TO app_user`, then `apply_migrations`. Fixture `app_pool` (function scope): `create_pool(app_dsn)` and, after the test, `TRUNCATE orgs, users, memberships, sessions, org_api_keys CASCADE` as owner. Every DB test is marked `@pytest.mark.db` and skips with reason "Postgres not reachable at TEST_DATABASE_URL" when the connect fails.

- [ ] **Step 1: Write failing tests** in `test_db_rls.py`:
  - `test_migrations_are_idempotent`: a second `apply_migrations` returns `[]`.
  - `test_rls_hides_other_org_keys`: insert orgs A, B and one key row for A (as owner); `org_tx(app_pool, B)` → `SELECT count(*) FROM org_api_keys` == 0; `org_tx(app_pool, A)` → 1.
  - `test_rls_blocks_cross_org_insert`: inside `org_tx(app_pool, B)` inserting a row with `org_id = A` raises `asyncpg.InsufficientPrivilegeError` (RLS `WITH CHECK` violation).
  - `test_no_org_context_sees_nothing`: plain `app_pool.fetchval("SELECT count(*) FROM org_api_keys")` == 0.
  - `test_one_active_key_per_org`: a second active row for the same org raises `asyncpg.UniqueViolationError`.
  - `test_one_org_per_user`: a second membership for the same user raises `UniqueViolationError`.
- [ ] **Step 2: Run** `docker compose up -d db && cd bff && pytest tests/test_db_rls.py -v` → FAIL (no module `app.db`).
- [ ] **Step 3: Implement** `init.sql`, `001_tenancy.sql`, `pool.py`, `migrate.py`, the fixtures, and the compose services.
- [ ] **Step 4: Run** the tests → PASS. Then `docker compose up migrate` exits 0, and a rerun prints no new migrations.
- [ ] **Step 5: Commit** `feat(db): Postgres with tenancy schema, app_user role and RLS on org keys`.

### Task 3: Secret cipher (AES-GCM with AAD)

**Files:**
- Create: `bff/app/keys/__init__.py`, `bff/app/keys/crypto.py`, `bff/tests/test_keys_crypto.py`
- Modify: `bff/requirements.txt` (+`pyjwt[crypto]`, which brings `cryptography`)

**Interfaces:**
- `class SecretCipher` in `crypto.py`:
  - `def __init__(self, master_key_b64: str, version: int = 1)`; raises `ValueError` unless the key decodes to exactly 32 bytes.
  - `def encrypt(self, plaintext: str, *, aad: bytes) -> Sealed`
  - `def decrypt(self, sealed: Sealed, *, aad: bytes) -> str`; raises `DecryptError` on a tag or AAD mismatch.
  - `@dataclass(frozen=True) class Sealed: ciphertext: bytes; nonce: bytes; kek_version: int` (12-byte random nonce).
- `def key_aad(org_id: UUID, key_id: UUID) -> bytes` → `org_id.bytes + key_id.bytes`; `def session_aad(id_hash: bytes) -> bytes` → `b"session:" + id_hash`.
- `DEV_KEY_ENCRYPTION_KEY` constant: base64 of 32 bytes, committed and clearly named dev-only.

- [ ] **Step 1: Write failing tests:** `test_round_trip`; `test_wrong_aad_fails` (encrypt with `key_aad(A, k)`, decrypt with `key_aad(B, k)` → `DecryptError`); `test_tampered_ciphertext_fails`; `test_nonce_is_unique_per_call`; `test_rejects_short_master_key`; `test_ciphertext_does_not_contain_plaintext` (`b"psk-mock-mockkey" not in sealed.ciphertext`).
- [ ] **Step 2: Run** `pytest tests/test_keys_crypto.py -v` → FAIL.
- [ ] **Step 3: Implement** with `cryptography.hazmat.primitives.ciphers.aead.AESGCM`.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(keys): AES-GCM secret cipher bound to org and key ids`.

### Task 4: Per-call API key, new error types, alert swap

**Files:**
- Modify: `bff/app/errors.py`, `bff/app/parasail/client.py`, `bff/app/parasail/errors.py`, `bff/app/parasail/constants.py` (drop `DEFAULT_API_KEY`), `ops/prometheus/rules.yml`, `ops/prometheus/rules.test.yml`, `web/src/lib/errorCopy.ts`
- Test: `bff/tests/test_parasail_client.py`, `bff/tests/test_parasail_errors.py`, `bff/tests/test_errors.py` (the existing `ErrorType` contract test), `web/tests/lib/errorCopy.test.ts`

**Interfaces:**
- `ErrorType` adds `UNAUTHENTICATED="unauthenticated"`, `FORBIDDEN="forbidden"`, `ORG_KEY_MISSING="org_key_missing"`, `ORG_KEY_REJECTED="org_key_rejected"`, `MODEL_NOT_AVAILABLE="model_not_available"`, `AUTH_UNAVAILABLE="auth_unavailable"`; removes `UPSTREAM_UNAUTHORIZED`.
- `normalize_upstream_error`: 401 → `ApiError(ORG_KEY_REJECTED, 502, "Parasail rejected your organization's API key.", False)`; 403 → `ApiError(MODEL_NOT_AVAILABLE, 403, "Your organization's API key can't use this model.", False)`.
- `ParasailClient.__init__(client, *, request_id=…, on_result=…)` and `ParasailClient.create(base_url, *, transport=None, request_id=…, on_result=…)`: no `api_key`. `get_models(*, api_key: str, simulate: int | None = None) -> dict`; `open_chat_stream(body, *, api_key: str, simulate=None) -> ChatStream`; `_headers(api_key: str)`.
- Alert `UpstreamUnauthorized` → `OrgKeyRejected`: same expr on `status="401"` only, `severity: ticket`, summary `"Parasail rejected an org's API key (401): the org's admin needs to replace it; check chat.stream_end / http.request logs by org_id."`. Update `rules.test.yml` to match (including the 403-only series not firing).
- `errorCopy.ts` COPY: remove `upstream_unauthorized`; add:
  - `unauthenticated: "Your session ended. Sign in again."`
  - `forbidden: "You don't have permission to do that."`
  - `org_key_missing: "Your organization hasn't added a Parasail API key yet."`
  - `org_key_rejected: "Parasail rejected your organization's API key. An admin needs to replace it."`
  - `model_not_available: "Your organization's key can't use this model. Pick another model."`
  - `auth_unavailable: "Sign-in service is unavailable. Retry in a moment."`

- [ ] **Step 1: Update the tests first:**
  - The client tests pass `api_key="psk-a-b"` per call and assert the `Authorization: Bearer psk-a-b` header per request (two calls with different keys → two different headers).
  - The errors tests assert the 401 and 403 mappings above.
  - The contract test lists the new enum set.
  - Vitest `errorCopy` covers each new type.
- [ ] **Step 2: Run** `pytest -q && (cd web && pnpm test)` → the new assertions FAIL.
- [ ] **Step 3: Implement.** Callers that break (`main.py`, `catalog.py`, `chat/service.py`) get a temporary `settings.parasail_api_key` pass-through so the suite stays green; Task 5 removes it.
- [ ] **Step 4: Run** `pytest -q`, `pnpm test`, and `docker run --rm -v $PWD/ops/prometheus:/p --entrypoint promtool prom/prometheus:v3.16.0 test rules /p/rules.test.yml` → all PASS.
- [ ] **Step 5: Commit** `feat(bff): per-call upstream key; org-key error types; OrgKeyRejected ticket alert`.

### Task 5: Identity + org-key dependencies, per-key catalog, route wiring

**Files:**
- Create: `bff/app/auth/__init__.py`, `bff/app/auth/identity.py`
- Modify: `bff/app/parasail/catalog.py`, `bff/app/chat/service.py`, `bff/app/chat/telemetry.py`, `bff/app/routes/deps.py`, `bff/app/routes/models.py`, `bff/app/routes/chat.py`, `bff/app/obs/middleware.py`, `bff/app/settings.py`, `bff/app/main.py`, `bff/tests/conftest.py`
- Test: `bff/tests/test_parasail_catalog.py`, `bff/tests/test_models_route.py`, `bff/tests/test_chat_route.py`, `bff/tests/test_chat_service.py`, `bff/tests/test_observability_http.py`, `bff/tests/test_settings.py`

**Interfaces:**
- `identity.py`:
  - `@dataclass(frozen=True) class Identity: user_id: UUID; org_id: UUID; role: Literal["admin","member"]; email: str; org_name: str`
  - `@dataclass(frozen=True) class OrgKey: key_id: UUID; secret: str = field(repr=False)`
- `catalog.py`: `ModelCatalog.__init__(client, api_key: str, ttl_s=…, clock=…, on_model=None)` (behavior unchanged otherwise). New `class Catalogs` with `__init__(client, *, on_model=None)`, `def for_key(self, key: OrgKey) -> ModelCatalog` (lazily created, keyed by `key.key_id`), and `def drop(self, key_id: UUID) -> None`.
- `ChatService.__init__(*, parasail, catalogs: Catalogs, metrics, clock=…)`; `start(payload, *, key: OrgKey, identity: Identity, faults, request_id)`. `chat.stream_end` adds `org_id`, `user_id`, `key_id` (as `str`).
- `deps.py`:
  - `async def get_identity(request) -> Identity`: placeholder that raises `ApiError(UNAUTHENTICATED, 401, "Sign in required.", False)`; Task 6 replaces the body.
  - `async def get_org_key(request, identity: IdentityDep) -> OrgKey`: placeholder that raises `ORG_KEY_MISSING` (409, "Your organization has no active Parasail API key."); Task 8 replaces the body.
  - `async def require_admin(identity: IdentityDep) -> Identity` → `FORBIDDEN` (403) unless the role is `admin`.
  - `IdentityDep`, `OrgKeyDep`, `AdminDep` (`Annotated`), `CatalogsDep`.
  - `get_identity` stores the result on `request.state.identity`.
- `/api/models` → `(catalogs.for_key(key)).refresh(simulate=…)` with `OrgKeyDep`; `/api/chat/completions` takes `IdentityDep` + `OrgKeyDep`.
- `ObservabilityMiddleware` access line adds `org_id` / `user_id` from `scope["state"]["identity"]` when present.
- `Settings`: remove `parasail_api_key` (and the Task 4 pass-through).
- `conftest.make_client(handler, *, identity: Identity | None = ALICE, key: OrgKey | None = ACME_KEY, **overrides)`: sets `app.dependency_overrides` for `get_identity` / `get_org_key`. `None` means the placeholder runs, so the test sees 401 / 409. It exports `ALICE` (admin), `BOB` (member, same org) and `ACME_KEY = OrgKey(uuid…, "psk-test-secret")`, and sets default header `Origin: http://testserver`.

- [ ] **Step 1: Update/add the tests:**
  - `test_catalogs_are_per_key`: two keys → two upstream `/v1/models` calls with different Bearer headers; `drop()` forces a refetch.
  - `test_models_requires_identity` (identity=None → 401 `unauthenticated`).
  - `test_models_without_key_is_org_key_missing` (key=None → 409).
  - `test_chat_uses_org_key` (the upstream request has `Bearer psk-test-secret`).
  - `test_stream_end_logs_org_user_key`: the log line has `org_id`, `user_id`, `key_id`, and `"psk-test-secret"` appears in no log line.
  - `test_access_log_has_org_id`.
  - Update `test_settings` for the removed field.
- [ ] **Step 2: Run** `pytest -q` → the new tests FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `pytest -q` → all PASS (existing route tests pass through the conftest overrides).
- [ ] **Step 5: Commit** `feat(bff): identity and org-key dependencies; per-key model catalog`.

### Task 6: WorkOS client, token verification, session store

**Files:**
- Create: `bff/app/auth/workos.py`, `bff/app/auth/tokens.py`, `bff/app/auth/sessions.py`, `bff/app/db/identity.py`, `bff/tests/auth_fixtures.py` (an RSA keypair plus a `make_token(**claims)` signer and a JWKS MockTransport handler), `bff/tests/test_auth_workos.py`, `bff/tests/test_auth_tokens.py`, `bff/tests/test_auth_sessions.py`
- Modify: `bff/app/settings.py`, `bff/app/routes/deps.py` (real `get_identity`)

**Interfaces:**
- `Settings` adds:
  - `database_url` (default `postgresql://app_user:app_user@localhost:5433/speedboat`)
  - `workos_api_base_url` (default `http://localhost:8081`)
  - `workos_authorize_base_url` (defaults to the API base)
  - `workos_client_id` (default `client_dev`), `workos_api_key` (default `sk_dev_secret`)
  - `workos_issuer` (default: the format from Task 1 built from the API base and client id)
  - `app_public_url` (default `http://localhost:8080`)
  - `cookie_secure` (default false)
  - `key_encryption_key` (default `DEV_KEY_ENCRYPTION_KEY`)
  - `session_ttl_s` (default 43200)

  `from_env` raises `ValueError("dev KEY_ENCRYPTION_KEY with a non-dev IdP")` when the KEK is the dev one and `workos_api_base_url` starts with `https://`.
- `workos.py`:
  - `class IdpError(Exception)` with `kind: Literal["invalid_grant", "unavailable"]`.
  - `@dataclass(frozen=True) class AuthResult: user_ext_id: str; email: str; org_ext_id: str | None; access_token: str; refresh_token: str = field(repr=False)`
  - `class WorkOSClient`:
    - `create(settings, *, transport=None)`
    - `authorize_url(state: str, redirect_uri: str) -> str`
    - `async authenticate_code(code: str) -> AuthResult`
    - `async authenticate_refresh(refresh_token: str) -> AuthResult`
    - `async get_organization_name(org_ext_id: str) -> str`
    - `aclose()`
  - Error mapping: transport errors / 5xx → `IdpError("unavailable")`; 400 `invalid_grant` → `IdpError("invalid_grant")`.
- `tokens.py`: `@dataclass(frozen=True) class Claims: sub: str; sid: str; org_ext_id: str | None; role: str; exp: int`. `class TokenVerifier(jwks_url: str, issuer: str, *, fetch=…)` with `verify(token: str) -> Claims`; it uses `jwt.PyJWKClient`, accepts only RS256, and requires `exp` and `iss`. Invalid → `jwt.InvalidTokenError`.
- `sessions.py`:
  - `class SessionStore(pool, cipher: SecretCipher, idp: WorkOSClient, verifier: TokenVerifier, *, ttl_s: int, clock=time.time)`
  - `async create(identity: Identity, claims: Claims, refresh_token: str) -> str` returns the raw cookie value: 32 random bytes, urlsafe-b64. Only `sha256(raw)` is stored; the refresh token is sealed with `session_aad(id_hash)`; `revalidate_at = claims.exp`, `expires_at = now + ttl_s`.
  - `async resolve(raw: str) -> Identity | None`:
    - Unknown or expired session → `None`.
    - Past `revalidate_at` → `SELECT … FOR UPDATE`, re-check, `authenticate_refresh`, verify, store the new refresh token and `revalidate_at`, update `role`.
    - The refreshed `org_ext_id` differs from the session's org → delete the session, return `None`.
    - `IdpError("invalid_grant")` → delete, return `None`.
    - `IdpError("unavailable")` → raise `ApiError(AUTH_UNAVAILABLE, 503, "Sign-in service is unavailable.", True)` and keep the row.
    - Joins `users` / `orgs` / `memberships` to build the `Identity`.
  - `async revoke(raw: str) -> None`.
- `upsert_identity(conn, *, org_ext_id, org_name, user_ext_id, email, role) -> Identity` in `bff/app/db/identity.py`: upsert the org by `external_id`, the user by `external_id`, and the membership on `user_id` (moves the user if WorkOS moved them; role updated).
- Real `get_identity`:
  - Missing `sb_session` cookie, or `resolve` returns `None` → 401 `unauthenticated`.
  - Mutating method with `Origin != settings.app_public_url` → 403 `forbidden`.

- [ ] **Step 1: Write failing tests:**
  - Tokens: `test_verify_ok`, `test_expired_rejected`, `test_wrong_issuer_rejected`, `test_hs256_rejected`, `test_unknown_kid_rejected`.
  - WorkOS (MockTransport): `test_authenticate_code_parses_result`, `test_invalid_grant_maps_to_idp_error`, `test_transport_error_is_unavailable`, `test_authorize_url_has_client_state_redirect`.
  - Sessions (`@pytest.mark.db`):
    - `test_create_then_resolve`
    - `test_cookie_value_not_stored` (the raw value is absent from the `sessions` table; `refresh_token_enc` doesn't contain the token)
    - `test_garbage_cookie_resolves_none`
    - `test_expired_session_resolves_none`
    - `test_revalidates_after_exp` (clock past exp → one refresh call; role change picked up)
    - `test_concurrent_revalidation_refreshes_once` (`asyncio.gather` of two `resolve` calls → exactly one `authenticate_refresh`; both return the identity)
    - `test_org_change_on_refresh_ends_session`
    - `test_invalid_grant_ends_session`
    - `test_idp_down_raises_auth_unavailable_and_keeps_session`
    - `test_upsert_identity_moves_membership`
  - Deps: `test_mutating_request_without_origin_is_forbidden`.
  - Settings: `test_dev_kek_with_https_idp_fails_fast`.
- [ ] **Step 2: Run** `pytest -q tests/test_auth_*.py tests/test_settings.py` → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(auth): WorkOS client, JWKS token verification, Postgres session store with locked refresh`.

### Task 7: Auth routes and app wiring

**Files:**
- Create: `bff/app/routes/auth.py`, `bff/tests/test_auth_routes.py`
- Modify: `bff/app/main.py` (create the pool, cipher, WorkOS client, verifier and `SessionStore` in `create_app`; close them in lifespan; `create_app(settings, *, registry=None, transport=None, idp_transport=None, pool=None)`), `bff/app/routes/deps.py` (`SessionsDep`, `WorkOSDep`), `docker-compose.yml` (`app` env: `DATABASE_URL=postgresql://app_user:app_user@db:5432/speedboat`, `WORKOS_API_BASE_URL=http://dev-idp:8081`, `WORKOS_AUTHORIZE_BASE_URL=http://localhost:8081`, `WORKOS_ISSUER` per Task 1, `APP_PUBLIC_URL=http://localhost:8080`; remove `PARASAIL_API_KEY`; `depends_on` db healthy + migrate completed + dev-idp healthy)

**Interfaces:**
- `GET /api/auth/login` → sets cookie `sb_oauth_state` (random 32 bytes, HttpOnly, SameSite=Lax, Path=/api/auth, Max-Age=600) → 302 to `workos.authorize_url(state, f"{app_public_url}/api/auth/callback")`.
- `GET /api/auth/callback?code&state` → 302 to `/` with `sb_session` set and `sb_oauth_state` cleared, or 302 to `/?auth_error=<reason>`:
  - `state_mismatch`: missing state, missing cookie, or not equal under `hmac.compare_digest`.
  - `login_failed`: `IdpError("invalid_grant")` or `InvalidTokenError`.
  - `no_organization`: `org_ext_id is None`.
  - `idp_unavailable`.

  On success: `get_organization_name`, then `upsert_identity` inside a transaction, then `SessionStore.create`.
- `GET /api/auth/me` (`IdentityDep`) → `{"user":{"id","email"},"org":{"id","name"},"role"}`.
- `POST /api/auth/logout` (`IdentityDep`) → revoke the session, clear the cookie, return 204.
- `/healthz`, `/api/config`, `/api/auth/login`, `/api/auth/callback` need no session.

- [ ] **Step 1: Write failing tests** (`@pytest.mark.db`, dev-idp behavior faked with a MockTransport and the `auth_fixtures` signer):
  - `test_login_redirects_with_state_cookie`
  - `test_callback_happy_path_sets_session_and_me_works`
  - `test_callback_state_mismatch_redirects_with_error`
  - `test_callback_reused_code_redirects_login_failed`
  - `test_callback_no_org_redirects_no_organization` (and no session row is created)
  - `test_callback_idp_down_redirects_idp_unavailable`
  - `test_me_without_cookie_is_401_envelope`
  - `test_forged_cookie_is_401_envelope`
  - `test_logout_revokes_then_me_is_401`
  - `test_session_cookie_flags` (HttpOnly, SameSite=lax, Path=/api; Secure only when `cookie_secure=True`)
- [ ] **Step 2: Run** `pytest tests/test_auth_routes.py -v` → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `pytest -q` → all PASS. `docker compose up --build`, open `http://localhost:8080/api/auth/login`, pick alice → lands on `/`, and `curl -b` with the cookie on `/api/auth/me` returns alice/Acme/admin.
- [ ] **Step 5: Commit** `feat(auth): login, callback, me and logout routes; compose wiring`.

### Task 8: Org key service, routes, dev seed

**Files:**
- Create: `bff/app/keys/service.py`, `bff/app/routes/org_key.py`, `bff/app/db/seed_dev.py`, `bff/tests/test_org_key_routes.py`
- Modify: `bff/app/routes/deps.py` (real `get_org_key`), `bff/app/main.py` (include the router), `bff/app/db/migrate.py` (call `seed_dev`)

**Interfaces:**
- `class OrgKeyService(pool, cipher: SecretCipher, catalogs: Catalogs)`:
  - `async active(identity) -> KeyMeta | None`
  - `async active_secret(identity) -> OrgKey | None`
  - `async replace(identity, *, name: str, secret: str) -> KeyMeta`: in one `org_tx`, revoke the current active row, then insert the new one; then `catalogs.drop(old_id)`.
  - `async revoke(identity) -> None`: also drops the catalog entry.
  - Every query runs in `org_tx(pool, identity.org_id)`.
- `@dataclass(frozen=True) class KeyMeta: id: UUID; name: str; prefix: str; last_four: str; created_by_email: str; created_at: datetime`.
  - `prefix` = everything up to and including the second `-` (`psk-<access>-`).
  - `last_four` = the last 4 characters of the secret.
- Routes:
  - `GET /api/org/key` (`IdentityDep`) → `{"key": KeyMeta | null}`.
  - `PUT /api/org/key` (`AdminDep`, body `{name: str 1..120, secret: str ≤ 512}`):
    - Strip the secret, then check it against the regex; mismatch → 400 `invalid_request` `"Expected a key like psk-<access>-<secret>."`. The secret is never echoed.
    - Success → 200 `{"key": KeyMeta}`.
  - `DELETE /api/org/key` (`AdminDep`) → 204.
- Real `get_org_key` → `service.active_secret(identity)`, or 409 `org_key_missing`.
- `seed_dev(conn, cipher)`:
  - Upserts orgs `org_acme`/"Acme" and `org_globex`/"Globex", plus user `user_alice` (membership admin), so `created_by` resolves.
  - Inserts Acme's active key `psk-mock-mockkey` named "Mock key" if none exists.
  - Idempotent.
  - Runs as owner with `set_config('app.org_id', …)` so RLS `WITH CHECK` passes.

- [ ] **Step 1: Write failing tests** (`@pytest.mark.db`, real `OrgKeyService` over `app_pool`, identity override from conftest):
  - `test_member_can_read_metadata_not_secret` (the response has no `secret` and no ciphertext)
  - `test_member_cannot_put_or_delete` (403 `forbidden`)
  - `test_admin_replace_revokes_previous` (exactly one active row; the old row has `revoked_at`)
  - `test_put_trims_whitespace` (`"  psk-a-b\n"` stored as `psk-a-b`, last_four `-a-b`)
  - `test_put_bad_format_is_400_without_echo` (the response text doesn't contain the submitted value)
  - `test_other_org_sees_no_key` (carol's identity → `{"key": null}`, and chat → 409)
  - `test_replace_drops_catalog_entry`
  - `test_seed_dev_is_idempotent`
  - `test_key_secret_never_logged` (scan the captured log records for the secret)
- [ ] **Step 2: Run** `pytest tests/test_org_key_routes.py -v` → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `pytest -q` → all PASS. With `docker compose up --build`: as alice, chat streams; as carol, `/api/models` → 409.
- [ ] **Step 5: Commit** `feat(keys): org-owned encrypted Parasail key with admin replace/revoke; dev seed`.

### Task 9: Web auth gate, identity header, per-user history

**Files:**
- Create: `web/src/components/AuthGate.tsx`, `web/src/components/SignIn.tsx`, `web/src/hooks/useMe.ts`
- Modify: `web/src/lib/api.ts`, `web/src/main.tsx` (wrap in `AuthGate`), `web/src/state/PlaygroundContext.tsx` (take `storageKey` prop), `web/src/state/persist.ts`, `web/src/components/Header.tsx`, `web/src/styles/app.css`
- Test: `web/tests/lib/api.test.ts`, `web/tests/state/persist.test.ts`

**Interfaces:**
- `api.ts`:
  - `type Me = { user: { id: string; email: string }; org: { id: string; name: string }; role: "admin" | "member" }`
  - `fetchMe(opts): Promise<Me | null>` (401 → `null`; other failures throw `ApiError`)
  - `logout(): Promise<void>`
  - `setUnauthenticatedHandler(fn: () => void): void`: `errorFromResponse` calls it whenever `type === "unauthenticated"`.
  - Mutating fetches send `credentials: "same-origin"`. That's the default for same-origin requests, so no change is needed, but assert it in a test.
- `persist.ts`: `storageKeyFor(userId: string): string` → `` `speedboat.playground.${userId}` ``; `LEGACY_STORAGE_KEY = "speedboat.playground"`; `dropLegacy(storage: Pick<Storage,"removeItem">): void`.
- `AuthGate`:
  - States: `loading` → `SignIn` (when `me === null`, showing `auth_error` copy from `?auth_error=` and then clearing it from the URL) → `<PlaygroundProvider key={me.user.id} storageKey={storageKeyFor(me.user.id)}><App me={me} /></PlaygroundProvider>`.
  - Calls `dropLegacy` once after the first signed-in load.
  - Its unauthenticated handler flips it back to `SignIn`.
- Sign-in copy (`auth_error` → text):
  - `state_mismatch` / `login_failed`: "Sign-in didn't complete. Try again."
  - `no_organization`: "Your account isn't in an organization yet. Ask an admin to invite you."
  - `idp_unavailable`: "Sign-in service is unavailable. Try again in a moment."
- `SignIn`: a button that does `window.location.assign("/api/auth/login")`.
- `Header` gets `me` and shows `org.name · user.email`, an "API key" button (opens the panel from Task 10), and "Sign out" (`logout()`, then show `SignIn`).

- [ ] **Step 1: Write failing tests:**
  - `fetchMe` returns `null` on 401 and parses 200.
  - The unauthenticated handler fires on a 401 envelope from `fetchModels`.
  - `storageKeyFor("u1") !== storageKeyFor("u2")`.
  - `dropLegacy` removes only the legacy key.
- [ ] **Step 2: Run** `cd web && pnpm test` → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `pnpm test && pnpm typecheck` → PASS. In the browser:
  - Sign in as alice and send a chat.
  - Sign out, then sign in as carol: no alice chats in the sidebar.
  - Sign back in as alice: alice's chats are back.
- [ ] **Step 5: Commit** `feat(web): sign-in gate, identity header, per-user local history`.

### Task 10: Web org key panel and keyless state

**Files:**
- Create: `web/src/components/OrgKeyPanel.tsx`
- Modify: `web/src/lib/api.ts`, `web/src/components/Header.tsx`, `web/src/components/ModelPicker.tsx` (or the `useModels` error rendering) for the `org_key_missing` notice, `web/src/styles/app.css`
- Test: `web/tests/lib/api.test.ts`

**Interfaces:**
- `api.ts`:
  - `type KeyMeta = { id: string; name: string; prefix: string; last_four: string; created_by_email: string; created_at: string }`
  - `getOrgKey(): Promise<KeyMeta | null>`
  - `putOrgKey(name: string, secret: string): Promise<KeyMeta>`
  - `revokeOrgKey(): Promise<void>`
  - All of these throw `ApiError` on failure.
- `OrgKeyPanel({ me, onChanged })`, a popover or dialog:
  - Shows `name · prefix…last_four · added by created_by_email · date`, or "No key yet".
  - For admins: a form with Name and Secret (`type="password" autocomplete="off"`) labelled "Replace key" (or "Add key" when there's none), and Revoke with a confirm.
  - Members see read-only status plus "Ask an admin to change it."
  - `onChanged` makes `useModels` retry.
- Keyless state: when `useModels` errors with `org_key_missing`, the picker area shows the copy from Task 4, plus an "Add key" button that opens the panel (admins only).

- [ ] **Step 1: Write failing tests:**
  - `putOrgKey` sends PUT JSON `{name, secret}` and returns the meta.
  - A 400 `invalid_request` surfaces the server message.
  - `getOrgKey` returns `null` for `{key:null}`.
- [ ] **Step 2: Run** `pnpm test` → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `pnpm test && pnpm typecheck` → PASS. In the browser:
  - carol sees the keyless notice, adds `psk-globex-test1`, and models load and chat streams.
  - bob sees a read-only panel.
- [ ] **Step 5: Commit** `feat(web): org API key panel and keyless model state`.

### Task 11: Docs and end-to-end verification

**Files:**
- Modify: `architecture-notes.md` (At a glance, diagram, **Auth**, **Data model** with the schema + RLS + tenancy, Error & resilience error table, Observability alert change, Tradeoffs, What I'd build next), `NOTES.md` (extension list, time, cuts, verification log), `README.md` (demo users table, the walkthrough, ports 8081/5433), `.env.example` (WorkOS block, `COOKIE_SECURE=true`, `KEY_ENCRYPTION_KEY=<openssl rand -base64 32>`, `DEV_SEED=false`, remove `PARASAIL_API_KEY`)

- [ ] **Step 1: Run** the spec's Verification section end to end on a clean `docker compose down -v && docker compose up --build`: steps 1–5, the log grep for `psk-`, `Bearer`, the cookie value and the refresh token, and the `psql` RLS check as `app_user`. Record the results with dates in NOTES "Verification".
- [ ] **Step 2: Write the docs.** Production-readiness score updated with its reasons. State plainly that the real WorkOS path was not run (unless a sandbox was available).
- [ ] **Step 3: Run** `cd bff && pytest -q` (with `db` up) and `cd web && pnpm test && pnpm typecheck` → all green.
- [ ] **Step 4: Commit** `docs: auth and multi-tenancy in architecture notes, NOTES and README`.

### Stretch (only if time remains; each is one task, its own commit)

- **S1 Validate on save:** `PUT /api/org/key` calls `parasail.get_models(api_key=secret)` before inserting. Upstream 401 → 400 `invalid_request` "Parasail rejected this key." Test: `test_put_rejected_key_is_400_and_not_stored`.
- **S2 `auth_events_total{event}`:** events `login_ok`, `login_failed`, `refresh_ok`, `refresh_failed`, `session_expired`, pre-created at 0. Test: each path increments its event.
- **S3 IdP logout redirect:** `POST /api/auth/logout` returns `{"logout_url": …}` built from the session's `sid`; dev-idp implements `GET /user_management/sessions/logout`; the web navigates to it.

Anything not built goes in NOTES "What I cut, and why".
