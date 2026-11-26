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


class ModelCatalog:
    def __init__(
        self,
        upstream: UpstreamClient,
        ttl_s: float = 300,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._upstream = upstream
        self._ttl_s = ttl_s
        self._clock = clock
        self._pricing: dict[str, Pricing | None] = {}
        self._loaded_at: float | None = None

    def update(self, models: list[dict]) -> None:
        catalog: dict[str, Pricing | None] = {}
        for m in models:
            p = m.get("pricing")
            catalog[m["id"]] = (
                Pricing(float(p["input_per_mtok_usd"]), float(p["output_per_mtok_usd"])) if p else None
            )
        self._pricing = catalog
        self._loaded_at = self._clock()

    async def ensure_loaded(self) -> None:
        if self._loaded_at is not None and self._clock() - self._loaded_at < self._ttl_s:
            return
        try:
            body = await self._upstream.get_models()
            self.update(body["data"])
        except ApiError as e:
            log_event("catalog.refresh_failed", error_type=e.type, code=e.status)

    def label_for(self, model: str) -> str:
        return model if model in self._pricing else "other"

    def pricing_for(self, model: str) -> Pricing | None:
        return self._pricing.get(model)
