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
`http://localhost:8080/api/auth/callback`).

Seed (`seed.json`): orgs `org_acme`, `org_globex`; users alice (acme, admin), bob (acme, member),
carol@globex.test (globex, admin), nora@none.test (no org).

## Deltas from WorkOS

- WorkOS docs confirmed: authenticate path/params/response fields, claim names, issuer format, JWKS path
  (`/sso/jwks/<client_id>`), refresh-token rotation. Not confirmed from docs (the pages fetched did not
  cover them): the authorize endpoint's exact params and the error body shape; Get Organization
  was not fetched. The brief's shapes are used for these.
- WorkOS user objects and responses carry many more fields (`object`, `email_verified`,
  `authentication_method`, ...); dev-idp returns only what the BFF consumes.
- WorkOS access tokens also carry `client_id`, `roles`, `permissions`, `jti`, etc.; omitted here.
- Real WorkOS allows PKCE (`code_verifier`) instead of `client_secret`; dev-idp always requires the secret.
- The WorkOS authorize endpoint renders AuthKit's hosted login; dev-idp renders a user picker (`/dev/pick`).
