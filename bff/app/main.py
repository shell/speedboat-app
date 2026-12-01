import os
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from prometheus_client import REGISTRY, CollectorRegistry, start_http_server

from .auth.sessions import SessionStore
from .auth.tokens import JwksFetch, TokenVerifier
from .auth.workos import WorkOSClient
from .db.pool import create_pool
from .keys.crypto import SecretCipher
from .keys.service import OrgKeyService
from .chat.service import ChatService
from .chat.telemetry import init_outcome_series
from .error_handlers import ErrorBoundaryMiddleware, install_error_handlers
from .obs.logging import configure_logging
from .obs.metrics import OTHER_LABEL, Metrics, upstream_result_counter
from .obs.middleware import ObservabilityMiddleware
from .obs.request_id import request_id_var
from .parasail import ENDPOINTS, TRACKED_STATUSES, Catalogs, ParasailClient
from .routes import auth as auth_routes
from .routes import chat as chat_routes
from .routes import meta as meta_routes
from .routes import models as models_routes
from .routes import org_key as org_key_routes
from .settings import Settings


def create_app(
    settings: Settings,
    *,
    registry: CollectorRegistry | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    idp_transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    registry = registry if registry is not None else CollectorRegistry()
    metrics = Metrics(registry)
    parasail = ParasailClient.create(
        settings.parasail_base_url,
        transport=transport,
        request_id=request_id_var.get,
        on_result=upstream_result_counter(metrics, ENDPOINTS, TRACKED_STATUSES),
    )
    catalogs = Catalogs(parasail, on_model=lambda model: init_outcome_series(metrics, model))
    init_outcome_series(metrics, OTHER_LABEL)
    chat = ChatService(parasail=parasail, catalogs=catalogs, metrics=metrics)
    workos = WorkOSClient.create(settings, transport=idp_transport)
    verifier = TokenVerifier(
        f"{settings.workos_api_base_url.rstrip('/')}/sso/jwks/{settings.workos_client_id}",
        settings.workos_issuer,
        fetch=_mock_jwks_fetch(idp_transport) if idp_transport is not None else None,
    )
    cipher = SecretCipher(settings.key_encryption_key)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        server = None
        # min_size=0: no connection is made here, so the app starts even if Postgres is down.
        pool = await create_pool(settings.database_url)
        app.state.pool = pool
        app.state.org_keys = OrgKeyService(pool, cipher, catalogs)
        app.state.sessions = SessionStore(
            pool, cipher, workos, verifier, ttl_s=settings.session_ttl_s
        )
        if settings.metrics_port is not None:
            server, _ = start_http_server(
                settings.metrics_port, addr=settings.metrics_addr, registry=registry
            )
        try:
            yield
        finally:
            await parasail.aclose()
            await workos.aclose()
            await pool.close()
            if server is not None:
                server.shutdown()
                server.server_close()

    configure_logging(settings.log_level)
    app = FastAPI(lifespan=lifespan)
    app.state.settings = settings
    app.state.catalogs = catalogs
    app.state.chat = chat
    app.state.workos = workos
    app.state.verifier = verifier
    install_error_handlers(app)
    # Last added runs first: Observability (request id, access log, metrics)
    # wraps ErrorBoundary, which turns unhandled exceptions into a 500 envelope.
    app.add_middleware(ErrorBoundaryMiddleware)
    app.add_middleware(ObservabilityMiddleware, metrics=metrics)

    app.include_router(auth_routes.router)
    app.include_router(models_routes.router)
    app.include_router(org_key_routes.router)
    app.include_router(chat_routes.router)
    app.include_router(meta_routes.router)

    return app


def _mock_jwks_fetch(transport: httpx.AsyncBaseTransport) -> JwksFetch:
    """JWKS fetch over the injected IdP transport (tests); production uses PyJWKClient's own fetch."""

    def fetch(url: str) -> dict:
        with httpx.Client(transport=transport) as client:  # type: ignore[arg-type]
            r = client.get(url)
            r.raise_for_status()
            return r.json()

    return fetch


def create_app_from_env() -> FastAPI:
    return create_app(Settings.from_env(os.environ), registry=REGISTRY)
