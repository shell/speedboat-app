import os

from fastapi import FastAPI

from .errors import install_error_handlers
from .settings import Settings


def create_app(settings: Settings) -> FastAPI:
    app = FastAPI()
    app.state.settings = settings
    install_error_handlers(app)

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok"}

    return app


def create_app_from_env() -> FastAPI:
    return create_app(Settings.from_env(os.environ))
