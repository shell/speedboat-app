from ..catalog import Pricing
from ..chat_stream import StreamStats
from .logging import log_event
from .metrics import Metrics


def finish_stream(
    stats: StreamStats,
    *,
    metrics: Metrics,
    pricing: Pricing | None,
    now: float,
    request_id: str | None = None,
) -> dict:
    """Record metrics and the chat.stream_end log for a finished stream (no content)."""
    try:
        model = stats.model_label
        ttft_ms = round((stats.first_token_at - stats.started_at) * 1000) if stats.first_token_at is not None else None
        duration_ms = round((now - stats.started_at) * 1000)
        prompt = completion = cost = None
        if stats.usage:
            prompt = stats.usage.get("prompt_tokens")
            completion = stats.usage.get("completion_tokens")
            if pricing is not None and prompt is not None and completion is not None:
                cost = prompt * pricing.input_per_mtok_usd / 1e6 + completion * pricing.output_per_mtok_usd / 1e6
        metrics.llm_stream_outcomes.labels(model, stats.outcome).inc()
        if ttft_ms is not None:
            metrics.llm_ttft.labels(model).observe(stats.first_token_at - stats.started_at)
        metrics.llm_stream_duration.labels(model).observe(now - stats.started_at)
        if prompt is not None:
            metrics.llm_tokens.labels(model, "prompt").inc(prompt)
        if completion is not None:
            metrics.llm_tokens.labels(model, "completion").inc(completion)
        if cost is not None:
            metrics.llm_cost.labels(model).inc(cost)
    finally:
        # Always release the gauge, even if a metric op above raises.
        metrics.llm_active_streams.dec()

    summary = {
        "model": model,
        "outcome": stats.outcome,
        "ttft_ms": ttft_ms,
        "duration_ms": duration_ms,
        "chunks": stats.chunks,
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "cost_usd": cost,
        "error_type": stats.error_type,
        "injected": stats.injected,
    }
    log_event("chat.stream_end", request_id=request_id, **summary)
    return summary
