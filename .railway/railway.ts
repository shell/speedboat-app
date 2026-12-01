// Railway Infrastructure as Code for the speedboat demo stack.
// Spec: docs/superpowers/specs/2026-12-01-railway-deploy-design.md
//
// Not type-checked locally. `pnpm install` at the repo root provides the `railway` SDK it imports. Apply from the repo root:
//   railway config plan     # shows the rendered values; read it before applying
//   railway config apply
//
// Railway reference strings such as ${{postgres.PGHOST}} are written in plain double-quoted
// strings, never template literals: backticks would treat ${...} as JS interpolation.
//
// Values marked "unverified" are not shown in the IaC docs. Check them in `railway config plan`.
// Fallback if the plan rejects raw references: set that variable once with `railway variables`
// and declare it as preserve() here.
import { defineRailway, github, postgres, preserve, project, service } from "railway/iac";

const REPO = "shell/speedboat-app";
const BRANCH = "master";
// Custom domain for the web service (CNAME at the DNS provider, DNS-only). The app's APP_PUBLIC_URL must
// name exactly one origin: session cookie, Origin check and the OAuth redirect_uri all derive from it.
const PUBLIC_HOST = "speedboat.penk.in";
// Railway-generated domain of the web service (`railway domain --service web`).
const GENERATED_WEB_HOST = "web-production-6553bd93.up.railway.app";

export default defineRailway(() => {
  const db = postgres("postgres");

  // Public demo URL. nginx serves the SPA and proxies /api to app over the private network.
  const web = service("web", {
    source: github(REPO, { branch: BRANCH, rootDirectory: "web" }),
    healthcheck: "/",
    domains: [{ domain: PUBLIC_HOST, port: 80 }],
    env: {
      PORT: "80",
      BFF_UPSTREAM: "app.railway.internal:8000",
    },
  });

  const mock = service("mock", {
    source: github(REPO, { branch: BRANCH, rootDirectory: "mock" }),
    start: "uvicorn main:app --host 0.0.0.0 --port 3001",
    healthcheck: "/healthz",
    env: {
      PORT: "3001",
    },
  });

  // Exactly one replica: signing keys and refresh tokens live in memory.
  const devIdp = service("dev-idp", {
    source: github(REPO, { branch: BRANCH, rootDirectory: "dev-idp" }),
    start: "uvicorn main:app --host 0.0.0.0 --port 8081",
    healthcheck: "/healthz",
    replicas: 1,
    env: {
      PORT: "8081",
      DEV_IDP_CLIENT_ID: "client_dev",
      DEV_IDP_CLIENT_SECRET: preserve(),
      DEV_IDP_ISSUER: "http://dev-idp.railway.internal:8081/user_management/client_dev",
      // unverified until `railway config plan`: raw reference to web's generated domain
      // Both hosts while the custom domain is being switched in; comma-separated. Literal on purpose:
      // once web has a custom domain, ${{web.RAILWAY_PUBLIC_DOMAIN}} resolves to it, not the generated one.
      DEV_IDP_REDIRECT_URIS:
        "https://" + GENERATED_WEB_HOST + "/api/auth/callback," +
        "https://" + PUBLIC_HOST + "/api/auth/callback",
      DEV_IDP_ACCESS_TTL: "300",
    },
  });

  const app = service("app", {
    source: github(REPO, { branch: BRANCH, rootDirectory: "bff" }),
    start: "uvicorn app.main:create_app_from_env --factory --host 0.0.0.0 --port 8000 --no-access-log",
    // Migrations, app_user role and the demo seed run before traffic. A failure keeps the old deploy.
    preDeploy: "python -m app.db.migrate",
    healthcheck: "/healthz",
    env: {
      PORT: "8000",
      METRICS_ADDR: "::",
      METRICS_PORT: "9464",
      LOG_LEVEL: "INFO",

      // Superuser URL, read only by the migrate step (see README, known trade-offs).
      MIGRATE_DATABASE_URL: db.env.DATABASE_URL,
      // unverified until `railway config plan`: composed from raw references; the app runs as app_user (NOBYPASSRLS)
      DATABASE_URL:
        "postgresql://app_user:${{APP_DB_PASSWORD}}@${{postgres.PGHOST}}:${{postgres.PGPORT}}/${{postgres.PGDATABASE}}",

      // Secrets: set once with `railway variables`, never in this file.
      KEY_ENCRYPTION_KEY: preserve(),
      APP_DB_PASSWORD: preserve(),

      PARASAIL_BASE_URL: "http://mock.railway.internal:3001",
      DEV_SEED: "true",
      BFF_ENABLE_FAULTS: "true",

      COOKIE_SECURE: "true",
      // unverified until `railway config plan`: raw references to other services' generated domains
      // The one public origin (cookie, Origin check, OAuth redirect_uri). Literal, not a web reference.
      APP_PUBLIC_URL: "https://" + PUBLIC_HOST,
      PROMETHEUS_PUBLIC_URL: "https://${{prometheus.RAILWAY_PUBLIC_DOMAIN}}",
      WORKOS_AUTHORIZE_BASE_URL: "https://${{dev-idp.RAILWAY_PUBLIC_DOMAIN}}",
      // unverified until `railway config plan`: reference to dev-idp's secret
      WORKOS_API_KEY: "${{dev-idp.DEV_IDP_CLIENT_SECRET}}",
      WORKOS_API_BASE_URL: "http://dev-idp.railway.internal:8081",
      WORKOS_CLIENT_ID: "client_dev",
    },
  });

  // Public, read-only UI; the image bakes in the Railway scrape config and rules.
  const prometheus = service("prometheus", {
    source: github(REPO, { branch: BRANCH, rootDirectory: "ops/prometheus" }),
    healthcheck: "/-/ready",
    env: {
      PORT: "9090",
    },
  });

  return project("speedboat", { resources: [db, web, mock, devIdp, app, prometheus] });
});
