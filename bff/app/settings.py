from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from .parasail.constants import DEFAULT_API_KEY, DEFAULT_BASE_URL


@dataclass(frozen=True)
class Settings:
    parasail_base_url: str
    parasail_api_key: str
    faults_enabled: bool
    prometheus_public_url: str | None
    metrics_port: int | None
    log_level: str

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Settings:
        metrics_port = int(env.get("METRICS_PORT", "9464"))
        return cls(
            parasail_base_url=env.get("PARASAIL_BASE_URL", DEFAULT_BASE_URL),
            parasail_api_key=env.get("PARASAIL_API_KEY", DEFAULT_API_KEY),
            faults_enabled=env.get("BFF_ENABLE_FAULTS", "").strip().lower() in ("1", "true"),
            prometheus_public_url=env.get("PROMETHEUS_PUBLIC_URL") or None,
            metrics_port=metrics_port or None,
            log_level=env.get("LOG_LEVEL", "INFO").upper(),
        )
