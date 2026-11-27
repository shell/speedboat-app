import logging
import time
from collections.abc import Callable
from dataclasses import dataclass

from .errors import ApiError
from .obs.logging import log_event
from .upstream import UpstreamClient


@dataclass(frozen=True)
class Pricing:
    input_per_mtok_usd: float
    output_per_mtok_usd: float


def _parse_pricing(p) -> Pricing | None:
    """Pricing is telemetry-only; a malformed block means "no cost", never an error."""
    if not isinstance(p, dict):
        return None
    try:
        return Pricing(float(p["input_per_mtok_usd"]), float(p["output_per_mtok_usd"]))
    except (KeyError, TypeError, ValueError):
        return None


class ModelCatalog:
    def __init__(
        self,
        upstream: UpstreamClient,
        ttl_s: float = 300,
        clock: Callable[[], float] = time.monotonic,
        on_model: Callable[[str], None] | None = None,
    ):
        self._upstream = upstream
        self._on_model = on_model
        self._ttl_s = ttl_s
        self._clock = clock
        self._pricing: dict[str, Pricing | None] = {}
        self._loaded_at: float | None = None

    def update(self, models: list[dict]) -> None:
        catalog: dict[str, Pricing | None] = {}
        for m in models:
            if not (isinstance(m, dict) and isinstance(m.get("id"), str)):
                continue
            catalog[m["id"]] = _parse_pricing(m.get("pricing"))
        self._pricing = catalog
        self._loaded_at = self._clock()
        if self._on_model is not None:
            for model_id in catalog:
                self._on_model(model_id)

    async def ensure_loaded(self) -> None:
        if self._loaded_at is not None and self._clock() - self._loaded_at < self._ttl_s:
            return
        try:
            body = await self._upstream.get_models()
            self.update(body["data"])
        except ApiError as e:
            log_event("catalog.refresh_failed", logging.WARNING, error_type=e.type, code=e.status)
        except Exception as e:
            # The catalog only feeds metric labels and cost; it must never break chat.
            log_event("catalog.refresh_failed", logging.WARNING, error_type=type(e).__name__)

    def label_for(self, model: str) -> str:
        return model if model in self._pricing else "other"

    def pricing_for(self, model: str) -> Pricing | None:
        return self._pricing.get(model)
