from ..obs.logging import log_event
from ..obs.metrics import Metrics
from ..parasail import Pricing
from ..parasail.stream import parse_usage
from .stream import StreamOutcome, StreamStats


def init_outcome_series(metrics: Metrics, model: str) -> None:
    """Pre-create a model's outcome series at 0 so increase()/rate() see the
    first drop as a 0 -> 1 step instead of a series appearing at 1."""
    for outcome in StreamOutcome:
        metrics.llm_stream_outcomes.labels(model, outcome)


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
        usage = parse_usage(stats.usage)
        prompt, completion = usage.prompt_tokens, usage.completion_tokens
        cost = None
        if pricing is not None and prompt is not None and completion is not None:
            cost = pricing.cost_usd(prompt, completion)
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
