# Auth + org-owned API keys (WorkOS-shaped OIDC, Postgres, RLS)

## Context

Today the BFF injects one env `PARASAIL_API_KEY` for everyone; there is no user identity, so anyone
reaching the app spends the key (`architecture-notes.md` §Auth calls this the biggest gap; prod-readiness 4/10).
The senior brief lists "Real auth" and a "Multi-tenant data model (org → user → resource)" as production-shape
signals, and reviewers "skim the auth surface". The user chose to **build** this now as a second extension.

Intended outcome: users sign in; each user belongs to **one org**; each org **owns its Parasail key** (pasted by an
org admin, encrypted at rest); every chat is spent on the caller's org key; tenants are isolated in the BFF *and*
in Postgres (RLS). `docker compose up` must still work offline with no `.env`.

## Decisions

| Decision | Choice | Who |
|---|---|---|
| Identity provider | WorkOS (AuthKit + Organizations) in prod | user |
| Local / offline | A `dev-idp` service that **mirrors WorkOS's User Management API shape**; flip `WORKOS_API_BASE_URL` to go real — same pattern as `PARASAIL_BASE_URL` mock→real | user (approach A) + my call (mirror WorkOS rather than generic OIDC, so there is one adapter, not two) |
| Data store | Plain Postgres (`postgres:17-alpine`, pinned), no Supabase | user |
| Tenant isolation | BFF scopes by session `org_id` **and** Postgres RLS on org-scoped tables | user (A) |
| Key source | Org admin pastes a `psk-…-…` key; BFF checks its format (upstream validation is a stretch task), encrypts, shows `prefix…last4`; replace / revoke | user |
| Org without a key | Chat blocked with typed error `org_key_missing`; no platform-key fallback | user |
| Model catalog | **Per-org**: listed with the org's own key, cached per `key_id`. No platform key in prod; env `PARASAIL_API_KEY` is removed from the BFF (kept only as the dev-seed value for Acme) | user |
| Time budget | ~2–3 h → core in full, the rest as stretch tasks (see Phases) | user |
| IdP org vs stored org | WorkOS is the source of truth. An unknown org is created on first login. `organization_selection_required` or no org → refuse login with a clear page. Org in a refreshed token ≠ session org → end the session (no tenant switch mid-session) | my call |
| Existing localStorage history | Dropped on first signed-in load (handing it to the first user to sign in would be the leak we're fixing) | my call |
| Persist this round | orgs, users, memberships, sessions, org_api_keys only. Chat history stays in localStorage | user |
| Membership | One org per user (`UNIQUE(user_id)` on memberships — the one constraint to drop for multi-org later) | user |
| Session model | Server-side session row + opaque HttpOnly cookie; IdP tokens never reach the browser | my call |
| DB access | `asyncpg` + hand-written SQL; numbered `.sql` migrations; tiny runner; no ORM | my call (minimal-tech) |
| Key encryption | AES-256-GCM (`cryptography`), master key from env `KEY_ENCRYPTION_KEY`, AAD = `org_id‖key_id`; one module to swap for KMS | my call |
| New BFF deps | `asyncpg`, `pyjwt[crypto]` (brings `cryptography`) | my call |
| New web deps | none | my call |

## Architecture

```
browser ──cookie sb_session──▶ nginx ──/api──▶ app (FastAPI) ──Bearer <org key>──▶ Parasail (mock|real)
   │                                             │  ├─ asyncpg (role app_user, SET LOCAL app.org_id) ──▶ db (Postgres)
   └─(login redirect)──▶ dev-idp :8081 ◀─────────┘  └─ authenticate / refresh / JWKS ──▶ dev-idp | api.workos.com
                          (WorkOS-shaped)
migrate (one-shot, owner role) ──▶ db        # runs migrations (+ dev seed) before app starts
```

## dev-idp (new service, `dev-idp/`, FastAPI single file + `seed.json`)

Mirrors the WorkOS endpoints the BFF uses (**phase 1 verifies exact shapes against current WorkOS docs**):
- `GET /user_management/authorize?client_id&redirect_uri&response_type=code&state` → dev "pick a user" HTML page → 302 `redirect_uri?code&state`.
- `POST /user_management/authenticate` with `grant_type=authorization_code|refresh_token` (+ `client_id`, `client_secret`) →
  `{user:{id,email,first_name,last_name}, organization_id, access_token, refresh_token}`.
  Access token: RS256 JWT `{iss, sub, sid, org_id, role, exp}`; TTL via `DEV_IDP_ACCESS_TTL` (default 300s; set low to demo refresh). Refresh tokens rotate and are single-use.
- `GET /sso/jwks/{client_id}` → JWKS (keypair generated at startup).
- `GET /user_management/sessions/logout?session_id&return_to` → revoke refresh family, 302.
- Seed: **Acme** (alice = admin, bob = member), **Globex** (carol = admin). Host port 8081 (browser) / `dev-idp:8081` (BFF).

## Postgres

- Compose `db` service with healthcheck; init script creates role `app_user` (LOGIN, no BYPASSRLS, not table owner). `migrate` service runs as owner, then the app starts (`depends_on: condition: service_completed_successfully`).
- Schema (migrations in `bff/app/db/migrations/NNN_*.sql`, runner `python -m app.db.migrate`, `schema_migrations` table):
  - `orgs(id uuid pk, external_id text unique, name, created_at)`
  - `users(id uuid pk, external_id text unique, email, created_at)`
  - `memberships(org_id fk, user_id fk UNIQUE, role text check in ('admin','member'), updated_at)`
  - `sessions(id_hash bytea pk, user_id, org_id, role, idp_session_id, refresh_token_enc bytea, revalidate_at, expires_at, created_at)`
  - `org_api_keys(id uuid pk, org_id fk, name, prefix, last_four, ciphertext bytea, nonce bytea, kek_version int, created_by fk users, created_at, revoked_at)` + partial unique index `(org_id) WHERE revoked_at IS NULL` (one active key per org).
- RLS on `org_api_keys` (and later `chats`): `USING / WITH CHECK (org_id = current_setting('app.org_id')::uuid)`. Every org-scoped request runs in a transaction that first does `SET LOCAL app.org_id = $1`. Login/session tables are looked up before an org is known and are not under RLS.
- Dev seed (`DEV_SEED=true` in compose, run by `migrate`): Acme org row with an active key (`psk-mock-mockkey`, encrypted with the dev KEK) so the golden path works instantly; Globex has no key (shows the blocked state).

## BFF changes (`bff/app/`)

- **`settings.py`**: remove `PARASAIL_API_KEY`; add `DATABASE_URL`, `WORKOS_API_BASE_URL`, `WORKOS_AUTHORIZE_BASE_URL` (browser-facing, defaults to API base), `WORKOS_CLIENT_ID`, `WORKOS_API_KEY`, `APP_PUBLIC_URL`, `COOKIE_SECURE`, `KEY_ENCRYPTION_KEY`, `SESSION_TTL`. Compose defaults for all, so no `.env`. Fail fast if the dev KEK is used with a non-dev IdP base URL.
- **`auth/` (new)**:
  - `workos.py`: httpx client for authorize-URL building, `authenticate(code|refresh_token)`, logout URL. Reuses `ParasailClient`'s patterns (timeouts, transport injection for tests).
  - `tokens.py`: verify access token via `jwt.PyJWKClient` (cached JWKS): signature, `exp`, `iss`; extract `sub, sid, org_id, role`.
  - `sessions.py`: create (random 32-byte id, store sha256, cookie = raw id), load, revoke. **Revalidation**: when `now > revalidate_at`, `SELECT … FOR UPDATE` the row, re-check, refresh with WorkOS, update role/org/revalidate_at; `invalid_grant` → delete session → 401. The row lock stops two concurrent requests from burning the rotating refresh token.
  - `routes/auth.py`: `GET /api/auth/login` (state in short-lived signed cookie → 302), `GET /api/auth/callback` (check state → authenticate → verify → upsert org/user/membership → session → cookie → 302 `/`; no org → error page), `GET /api/auth/me`, `POST /api/auth/logout` (delete session; returning the IdP logout URL is a stretch task).
  - Cookie `sb_session`: HttpOnly, SameSite=Lax, Path=/api, Secure when `COOKIE_SECURE`. Non-GET `/api` requests must carry an `Origin` equal to `APP_PUBLIC_URL` (CSRF).
- **`routes/deps.py`**: `SessionDep` (401 `unauthenticated`), `AdminDep` (403 `forbidden`), `OrgDbDep` (transaction with `SET LOCAL app.org_id`), `OrgKeyDep` (decrypt the org's active key, or `org_key_missing`). `/api/models`, `/api/chat/completions`, `/api/org/key` require a session; `/healthz`, `/api/config`, `/api/auth/*` do not.
- **`keys/` (new)**: `crypto.py` (AES-GCM encrypt/decrypt with AAD, `kek_version`), `service.py`, `routes/org_key.py`:
  `GET /api/org/key` (any member: metadata only), `PUT /api/org/key` (admin: `{name, secret}` → format check (mock's regex) → [stretch: upstream `GET /v1/models` with that key] → insert, revoking the previous active key in the same transaction), `DELETE /api/org/key` (admin: revoke).
- **`parasail/client.py`**: per-call `api_key` on `get_models` / `open_chat_stream`; `_headers(api_key)`; the client no longer holds a key. `Settings.parasail_api_key` is removed.
- **`parasail/catalog.py`**: `ModelCatalog` becomes keyed by `key_id` (same TTL/caching logic, one entry per active key; entry dropped on key replace/revoke). `/api/models` takes `OrgKeyDep`; chat's `catalog.has(model)` and pricing lookups use the caller's key entry. Keyless org → `/api/models` returns `org_key_missing`, and the web shows an empty picker + notice.
- **`errors.py` `ErrorType`** (contract-tested API change): add `UNAUTHENTICATED` (401), `FORBIDDEN` (403), `ORG_KEY_MISSING` (409, not retryable), `ORG_KEY_REJECTED` (upstream 401 with an org key → 502, not retryable), `MODEL_NOT_AVAILABLE` (upstream 403 → 403, not retryable: the key is valid but can't use this model). `AUTH_UNAVAILABLE` (IdP unreachable during sign-in revalidation → 503, retryable; the session is kept). `UPSTREAM_UNAUTHORIZED` is removed (no platform key left to misconfigure); update `web/src/lib/errorCopy.ts` and the contract test together.
- **Observability**: `org_id`, `user_id` and `key_id` on the access log line and `chat.stream_end` (never on metric labels). Alerts: `UpstreamUnauthorized` (pages on the first 401) is replaced by `OrgKeyRejected`, a ticket rather than a page, because one org's revoked key must not page everyone. Stretch: `auth_events_total{event}` (login_ok, login_failed, refresh_ok, refresh_failed, session_expired).

## Web changes (`web/src/`)

- `lib/api.ts`: `getMe()`, `logout()`, `getOrgKey()`, `putOrgKey()`, `revokeOrgKey()`; a global `unauthenticated` → sign-in gate.
- `App.tsx`: on load `GET /api/auth/me`. 401 → Sign-in screen; the button does a full-page navigation to `/api/auth/login`.
- `Header.tsx`: org name, user email, Sign out; an "API key" entry for admins.
- New `OrgKeyPanel.tsx`: active key `name · prefix…last4 · added by · date`; admin form (name + password-type secret input, `autocomplete=off`) to replace, plus Revoke; members see read-only status.
- `lib/errorCopy.ts`: copy for `unauthenticated`, `forbidden`, `org_key_missing` (admins get a link to the panel), `org_key_rejected`, `model_not_available`.
- `state/persist.ts`: namespace the localStorage key by user id. Otherwise two users on one browser would see each other's history (a tenant leak).

## Compose / config

- Add `db`, `migrate`, `dev-idp`. `app` depends on `db` healthy, `migrate` completed, `dev-idp` healthy.
- `.env.example`: a WorkOS block (`WORKOS_API_BASE_URL=https://api.workos.com`, client id, API key, redirect URI note), `COOKIE_SECURE=true`, a real `KEY_ENCRYPTION_KEY`, `DEV_SEED=false`.

## Phases (each ends committed + green, TDD) — budget ~2–3 h

**Core (planned in full):**
1. **Contract + dev-idp:** confirm WorkOS authorize/authenticate/JWKS shapes and token claims from the docs; build dev-idp + tests; add it to compose.
2. **Postgres:** `db` + `migrate` services, roles, migrations, RLS on `org_api_keys`, dev seed; a pytest fixture against a real Postgres (`TEST_DATABASE_URL`, compose `db`); an RLS isolation test (an org-B context reads zero org-A rows, and inserting with org A's id fails).
3. **Sessions + auth routes:** tokens, sessions (incl. the concurrent-refresh test and the org-mismatch → end-session test), login/callback/me/logout, Origin check, new error types + contract test, `SessionDep` on the existing routes.
4. **Org keys:** crypto (round-trip; tampered AAD fails), key routes + role checks + format check, per-request key into chat and the per-org catalog, `org_key_missing` / `org_key_rejected` / `model_not_available`, log fields, alert rule swap.
5. **Web:** sign-in gate, header identity, OrgKeyPanel, error copy, per-user persistence namespace + legacy drop (Vitest for api + persist).
6. **Docs:** `architecture-notes.md` (Auth, Data model schema, RLS, refresh story, KMS/WorkOS swap), `NOTES.md`, README (demo users and the walkthrough), `.env.example`.

**Stretch (planned as single tasks, built only if time allows):** validate-on-save upstream call → `auth_events_total` → IdP logout redirect. Anything not built goes in NOTES "What I cut".

## Verification

- `pytest` (with compose `db` up) and `pnpm test` green.
- `docker compose up --build` from clean, no `.env`:
  1. Open :8080 → sign-in screen → dev-idp picker → **alice (Acme admin)** → chat streams on Acme's seeded key; API-key panel shows `psk-mock-…` + last 4.
  2. **bob (Acme member)** → chat works; key panel read-only; `PUT /api/org/key` → 403 `forbidden`.
  3. **carol (Globex admin)** → empty model picker + `org_key_missing` notice with a link; she can't see Acme's key; adds a key → models load, chat works.
  4. With `DEV_IDP_ACCESS_TTL=30`, keep chatting past 30s → session refreshes silently (the session row's `revalidate_at` advances); revoke carol's refresh family in dev-idp → next revalidation → sign-in screen.
  5. Simulated upstream 401 on a chat → `org_key_rejected`, and `OrgKeyRejected` fires immediately (`for: 0m`) as a ticket; simulated 403 → `model_not_available`.
- Logs: `grep` for `psk-`, `Bearer`, cookie values, refresh tokens → zero matches; `chat.stream_end` carries `org_id`/`user_id`/`key_id`.
- `psql` as `app_user` with no `app.org_id` set → `SELECT * FROM org_api_keys` errors or returns nothing; ciphertext column is not the plaintext key.
- If a WorkOS sandbox account is available: set the WorkOS block in `.env`, rerun steps 1–3 (not verifiable without an account; say so in NOTES).
