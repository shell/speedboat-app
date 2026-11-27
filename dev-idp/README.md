# dev-idp

Dev-only, in-memory stand-in for the WorkOS User Management API so
`docker compose up` works without a WorkOS account. Never use in production.
Run tests: `python -m pytest` from this directory (`pip install -r requirements-dev.txt`).

## Contract (what the BFF codes against)

WorkOS references: [authenticate](https://workos.com/docs/reference/authkit/authentication),
[access token](https://workos.com/docs/reference/authkit/session-tokens/access-token),
[user management reference](https://workos.com/docs/reference/user-management).
Production base URL is `https://api.workos.com`; dev-idp is `http://dev-idp:8081`
(host: `http://localhost:8081`, which is what the browser must use for `/authorize`).

| Endpoint | Notes |
|---|---|
| `GET /user_management/authorize?client_id&redirect_uri&response_type=code&state&provider=authkit` | Dev: HTML user picker; picking redirects `302 {redirect_uri}?code=..&state=..`. `redirect_uri` must be in `DEV_IDP_REDIRECT_URIS`, else 400. |
| `POST /user_management/authenticate` | JSON `{client_id, client_secret, grant_type:"authorization_code", code}` or `{..., grant_type:"refresh_token", refresh_token}`. 200 `{user:{id,email,first_name,last_name}, organization_id, access_token, refresh_token}`. Bad/used code or refresh token: 400 `{"error":"invalid_grant","error_description":..}`. Wrong secret: 401. |
| `GET /organizations/{id}` | `Authorization: Bearer <client_secret>` (WorkOS: API key). Returns `{id, name}`. |
| `GET /sso/jwks/{client_id}` | JWKS, RSA key generated at startup (changes on restart), `kid` set. |
| `POST /dev/revoke?email=` | Dev only. Drops that user's refresh tokens. |
| `GET /healthz` | |

Access token: RS256, header `kid`, claims `iss, sub (user id), sid (session id), org_id, role, iat, exp`.
`org_id`/`role` are omitted for the org-less user (`organization_id: null` in the response).
No `aud` claim (WorkOS AuthKit tokens have none either). Issuer:
`{DEV_IDP_ISSUER}`, default `http://dev-idp:8081/user_management/client_dev`
(WorkOS: `https://api.workos.com/user_management/<client_id>`). The access token TTL is
`DEV_IDP_ACCESS_TTL` (default 300 s). Refresh tokens are opaque, single-use and rotated on
every refresh; the session id (`sid`) is preserved across refreshes. Codes expire after 60 s.

Env: `DEV_IDP_CLIENT_ID` (client_dev), `DEV_IDP_CLIENT_SECRET` (sk_dev_secret),
`DEV_IDP_ISSUER`, `DEV_IDP_ACCESS_TTL`, `DEV_IDP_REDIRECT_URIS` (comma list, default
`http://localhost:8080/api/auth/callback` and `http://localhost:5173/api/auth/callback`, the Vite dev server).

Seed (`seed.json`): orgs `org_acme`, `org_globex`; users alice (acme, admin), bob (acme, member),
carol@globex.test (globex, admin), nora@none.test (no org).

## Deltas from WorkOS

Sources: [get authorization URL](https://workos.com/docs/reference/user-management/authentication/get-authorization-url),
[get organization](https://workos.com/docs/reference/organization/get), authenticate and access-token pages above.

Confirmed identical: authorize path `GET /user_management/authorize` with `response_type=code`, `client_id`,
`redirect_uri`, `provider=authkit`, `state` (state is echoed back with `code` on redirect); authenticate path,
params and response fields; `GET /organizations/{id}` with `Authorization: Bearer <api key>`; claim names,
issuer format and JWKS path; refresh-token rotation.

Deltas:
- Authorize errors: WorkOS redirects to `redirect_uri` with `error`/`error_description`. dev-idp returns 400
  for an unregistered `redirect_uri` (never redirects to an unlisted URI) and for a wrong client_id.
  WorkOS's `url`-returning wording refers to SDK helpers; the endpoint itself redirects in the browser.
- Authenticate errors: undocumented by WorkOS. The reference pages
  ([authentication](https://workos.com/docs/reference/authkit/authentication),
  [authorize](https://workos.com/docs/reference/user-management/authentication/get-authorization-url);
  `/authentication/errors` just redirects to the former) give no error schema or status for a bad
  `client_secret`; no consolidated error-code list exists. WorkOS's blog and CLI-auth docs show 400
  `{"error":"invalid_grant"}` for dead refresh tokens/codes and `invalid_request` (e.g. "Missing refresh
  token.") for malformed input; its SDKs map 401 to an authentication error. dev-idp uses 400 `invalid_grant`,
  400 `invalid_request`, and 401 `invalid_client` for a wrong secret. Branch on `error`, not the description.
- Get Organization: WorkOS returns the full object (`object`, `id`, `name`, `domains`, `metadata`,
  `created_at`, `updated_at`, ...); dev-idp returns only `{id, name}`, the fields the BFF consumes.
  A non-organization Bearer token is 401 here.
- WorkOS user objects and responses carry more fields (`object`, `email_verified`, `authentication_method`, ...);
  dev-idp returns only what the BFF consumes.
- WorkOS access tokens also carry `client_id`, `roles`, `permissions`, `jti`, etc.; omitted here.
- WorkOS supports PKCE (`code_verifier`) instead of `client_secret`; dev-idp always requires the secret.
- WorkOS authorize renders AuthKit's hosted login; dev-idp renders a user picker (`/dev/pick`).
