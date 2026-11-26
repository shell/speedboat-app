import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from prometheus_client import REGISTRY, CollectorRegistry, start_http_server

from .errors import install_error_handlers
from .obs.logging import configure_logging
from .obs.metrics import Metrics
from .obs.middleware import ObservabilityMiddleware
from .settings import Settings


def create_app(settings: Settings, *, registry: CollectorRegistry | None = None) -> FastAPI:
    registry = registry if registry is not None else CollectorRegistry()
    metrics = Metrics(registry)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        server = None
        if settings.metrics_port is not None:
            server, _ = start_http_server(settings.metrics_port, registry=registry)
        try:
            yield
        finally:
            if server is not None:
                server.shutdown()
                server.server_close()

    configure_logging(settings.log_level)
    app = FastAPI(lifespan=lifespan)
    app.state.settings = settings
    app.state.metrics = metrics
    install_error_handlers(app)
    app.add_middleware(ObservabilityMiddleware, metrics=metrics)

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok"}

    return app


def create_app_from_env() -> FastAPI:
    return create_app(Settings.from_env(os.environ), registry=REGISTRY)
