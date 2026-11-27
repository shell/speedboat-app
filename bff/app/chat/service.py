import logging
import time
from collections.abc import Callable

from ..faults import Faults
from ..obs.logging import log_event
from ..obs.metrics import Metrics
from ..parasail import ModelCatalog, ParasailClient, Pricing
from .stream import RelayStream, StreamStats
from .telemetry import finish_stream, model_label


class ChatService:
    """The chat feature: opens the upstream stream, relays it, and owns its telemetry lifecycle."""

    def __init__(
        self,
        *,
        parasail: ParasailClient,
        catalog: ModelCatalog,
        metrics: Metrics,
        api_key: str,  # temporary: Task 5 passes the org key per call
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._parasail = parasail
        self._catalog = catalog
        self._metrics = metrics
        self._api_key = api_key
        self._clock = clock

    async def start(self, payload: dict, *, faults: Faults, request_id: str) -> RelayStream:
        """Open the upstream stream and return the browser-facing SSE byte stream.

        Raises ApiError before any byte is produced (catalog/upstream pre-stream failures), so the
        route answers with a JSON envelope. `payload` is the validated request body (has "model").
        """
        started_at = self._clock()
        model = payload["model"]
        await self._catalog.ensure_loaded()
        # Built before opening upstream so a failure here cannot leak the response.
        stats = StreamStats(model_label=model_label(model, known=self._catalog.knows(model)), started_at=started_at)
        pricing = self._catalog.pricing_for(model)
        stream = await self._parasail.open_chat_stream(payload, api_key=self._api_key, simulate=faults.simulate)
        self._metrics.llm_active_streams.inc()
        return RelayStream(
            stream,
            stats,
            request_id=request_id,
            drop_after=faults.drop_after,
            on_finish=lambda s: self._finish(s, pricing, request_id),
            clock=self._clock,
        )

    def _finish(self, stats: StreamStats, pricing: Pricing | None, request_id: str) -> None:
        # May run outside the request context (async-generator finalizer) and
        # must never raise: telemetry cannot break stream teardown.
        try:
            finish_stream(
                stats, metrics=self._metrics, pricing=pricing, now=self._clock(), request_id=request_id
            )
        except Exception as e:
            log_event("chat.telemetry_failed", logging.ERROR, request_id=request_id, error_type=type(e).__name__)
        finally:
            self._metrics.llm_active_streams.dec()
