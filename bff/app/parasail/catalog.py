import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID

from ..auth.identity import OrgKey
from ..errors import ApiError
from ..obs.logging import log_event
from .client import ParasailClient
from .constants import CATALOG_TTL_S, TOKENS_PER_MTOK


@dataclass(frozen=True)
class Pricing:
    input_per_mtok_usd: float
    output_per_mtok_usd: float

    def cost_usd(self, prompt_tokens: int, completion_tokens: int) -> float:
        return (
            prompt_tokens * self.input_per_mtok_usd + completion_tokens * self.output_per_mtok_usd
        ) / TOKENS_PER_MTOK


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
        client: ParasailClient,
        api_key: str,
        ttl_s: float = CATALOG_TTL_S,
        clock: Callable[[], float] = time.monotonic,
        on_model: Callable[[str], None] | None = None,
    ):
        self._client = client
        self._api_key = api_key
        self._on_model = on_model
        self._ttl_s = ttl_s
        self._clock = clock
        self._pricing: dict[str, Pricing | None] = {}
        self._loaded_at: float | None = None

    def _ingest(self, models: list[dict]) -> None:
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

    async def refresh(self, *, simulate: int | None = None) -> dict:
        """Fetch and ingest the model list; return the upstream body unchanged. Errors propagate (the models route needs the upstream status)."""
        body = await self._client.get_models(api_key=self._api_key, simulate=simulate)
        self._ingest(body["data"])
        return body

    async def ensure_loaded(self) -> None:
        """TTL-gated refresh for the chat path; failures are logged as catalog.refresh_failed, never raised."""
        if self._loaded_at is not None and self._clock() - self._loaded_at < self._ttl_s:
            return
        try:
            await self.refresh()
        except ApiError as e:
            log_event("catalog.refresh_failed", logging.WARNING, error_type=e.type, code=e.status)
        except Exception as e:
            # The catalog only feeds metric labels and cost; it must never break chat.
            log_event("catalog.refresh_failed", logging.WARNING, error_type=type(e).__name__)

    def knows(self, model: str) -> bool:
        return model in self._pricing

    def pricing_for(self, model: str) -> Pricing | None:
        return self._pricing.get(model)


class Catalogs:
    """One ModelCatalog per org key (keyed by key_id), created on first use.

    A catalog is bound to the secret it was created with, so rotating or revoking a key
    must call drop(); the next for_key() then builds a fresh catalog.
    """

    def __init__(self, client: ParasailClient, *, on_model: Callable[[str], None] | None = None):
        self._client = client
        self._on_model = on_model
        self._by_key: dict[UUID, ModelCatalog] = {}

    def for_key(self, key: OrgKey) -> ModelCatalog:
        catalog = self._by_key.get(key.key_id)
        if catalog is None:
            catalog = self._by_key[key.key_id] = ModelCatalog(self._client, key.secret, on_model=self._on_model)
        return catalog

    def drop(self, key_id: UUID) -> None:
        self._by_key.pop(key_id, None)
