import logging
import time
from collections.abc import Callable

from ..auth.identity import Identity, OrgKey
from ..faults import Faults
from ..obs.logging import log_event
from ..obs.metrics import Metrics
from ..parasail import Catalogs, ParasailClient, Pricing
from ..parasail.errors import normalize_upstream_error
from .stream import RelayStream, StreamStats
from .telemetry import finish_stream, model_label


class ChatService:
    """The chat feature: opens the upstream stream, relays it, and owns its telemetry lifecycle."""

    def __init__(
        self,
        *,
        parasail: ParasailClient,
        catalogs: Catalogs,
        metrics: Metrics,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._parasail = parasail
        self._catalogs = catalogs
        self._metrics = metrics
        self._clock = clock

    async def start(
        self, payload: dict, *, key: OrgKey, identity: Identity, faults: Faults, request_id: str
    ) -> RelayStream:
        """Open the upstream stream and return the browser-facing SSE byte stream.

        Raises ApiError before any byte is produced (catalog/upstream pre-stream failures), so the
        route answers with a JSON envelope. `payload` is the validated request body (has "model").
        """
        started_at = self._clock()
        model = payload["model"]
        catalog = self._catalogs.for_key(key)
        await catalog.ensure_loaded()
        # Built before opening upstream so a failure here cannot leak the response.
        stats = StreamStats(model_label=model_label(model, known=catalog.knows(model)), started_at=started_at)
        pricing = catalog.pricing_for(model)
        context = {"org_id": str(identity.org_id), "user_id": str(identity.user_id), "key_id": str(key.key_id)}
        # Both faults set: the simulated error arrives mid-stream after the drop point instead of up front.
        midstream = faults.simulate is not None and faults.drop_after is not None
        stream = await self._parasail.open_chat_stream(
            payload, api_key=key.secret, simulate=None if midstream else faults.simulate
        )
        self._metrics.llm_active_streams.inc()
        return RelayStream(
            stream,
            stats,
            request_id=request_id,
            drop_after=faults.drop_after,
            on_finish=lambda s: self._finish(s, pricing, request_id, context),
            clock=self._clock,
            drop_error=normalize_upstream_error(faults.simulate, b"") if midstream else None,
        )

    def _finish(self, stats: StreamStats, pricing: Pricing | None, request_id: str, context: dict) -> None:
        # May run outside the request context (async-generator finalizer) and
        # must never raise: telemetry cannot break stream teardown.
        try:
            finish_stream(
                stats, metrics=self._metrics, pricing=pricing, now=self._clock(), request_id=request_id, context=context
            )
        except Exception as e:
            log_event("chat.telemetry_failed", logging.ERROR, request_id=request_id, error_type=type(e).__name__)
        finally:
            self._metrics.llm_active_streams.dec()
