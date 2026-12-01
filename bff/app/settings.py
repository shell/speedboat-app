from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from .keys.crypto import DEV_KEY_ENCRYPTION_KEY
from .parasail.constants import DEFAULT_BASE_URL

DEFAULT_DATABASE_URL = "postgresql://app_user:app_user@localhost:5433/speedboat"


@dataclass(frozen=True)
class Settings:
    parasail_base_url: str
    faults_enabled: bool
    prometheus_public_url: str | None
    metrics_port: int | None
    log_level: str
    database_url: str = field(default=DEFAULT_DATABASE_URL, repr=False)
    app_public_url: str = "http://localhost:8080"
    cookie_secure: bool = False
    metrics_addr: str = "0.0.0.0"
    key_encryption_key: str = field(default=DEV_KEY_ENCRYPTION_KEY, repr=False)
    session_ttl_s: int = 43200

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Settings:
        metrics_port = int(env.get("METRICS_PORT", "9464"))
        settings = cls(
            parasail_base_url=env.get("PARASAIL_BASE_URL", DEFAULT_BASE_URL),
            faults_enabled=_flag(env.get("BFF_ENABLE_FAULTS", "")),
            prometheus_public_url=env.get("PROMETHEUS_PUBLIC_URL") or None,
            metrics_port=metrics_port or None,
            metrics_addr=env.get("METRICS_ADDR") or "0.0.0.0",
            log_level=env.get("LOG_LEVEL", "INFO").upper(),
            database_url=env.get("DATABASE_URL") or DEFAULT_DATABASE_URL,
            app_public_url=(env.get("APP_PUBLIC_URL") or "http://localhost:8080").rstrip("/"),
            cookie_secure=_flag(env.get("COOKIE_SECURE", "")),
            key_encryption_key=env.get("KEY_ENCRYPTION_KEY") or DEV_KEY_ENCRYPTION_KEY,
            session_ttl_s=int(env.get("SESSION_TTL_S", "43200")),
        )
        if settings.key_encryption_key == DEV_KEY_ENCRYPTION_KEY and settings.cookie_secure:
            raise ValueError("dev KEY_ENCRYPTION_KEY with COOKIE_SECURE")
        return settings


def _flag(raw: str) -> bool:
    return raw.strip().lower() in ("1", "true")
