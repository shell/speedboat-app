import os
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from prometheus_client import REGISTRY, CollectorRegistry, start_http_server

from .catalog import ModelCatalog
from .errors import install_error_handlers
from .obs.logging import configure_logging
from .obs.metrics import Metrics
from .obs.middleware import ObservabilityMiddleware
from .routes import chat as chat_routes
from .routes import meta as meta_routes
from .routes import models as models_routes
from .settings import Settings
from .upstream import UpstreamClient


def create_app(
    settings: Settings,
    *,
    registry: CollectorRegistry | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    registry = registry if registry is not None else CollectorRegistry()
    metrics = Metrics(registry)
    http_client = httpx.AsyncClient(
        base_url=settings.parasail_base_url,
        transport=transport,
        timeout=httpx.Timeout(connect=5, read=30, write=10, pool=5),
    )
    upstream = UpstreamClient(http_client, settings.parasail_api_key, metrics)
    catalog = ModelCatalog(upstream, on_model=metrics.init_model_series)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        server = None
        if settings.metrics_port is not None:
            server, _ = start_http_server(settings.metrics_port, registry=registry)
        try:
            yield
        finally:
            await http_client.aclose()
            if server is not None:
                server.shutdown()
                server.server_close()

    configure_logging(settings.log_level)
    app = FastAPI(lifespan=lifespan)
    app.state.settings = settings
    app.state.metrics = metrics
    app.state.upstream = upstream
    app.state.catalog = catalog
    install_error_handlers(app)
    app.add_middleware(ObservabilityMiddleware, metrics=metrics)

    app.include_router(models_routes.router)
    app.include_router(chat_routes.router)
    app.include_router(meta_routes.router)

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok"}

    return app


def create_app_from_env() -> FastAPI:
    return create_app(Settings.from_env(os.environ), registry=REGISTRY)
