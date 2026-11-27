"""Shape of one OpenAI-compatible `chat.completion.chunk` SSE payload."""

import json
from dataclasses import dataclass


@dataclass(frozen=True)
class Chunk:
    content: str | None = None  # non-empty delta text, if any
    usage: dict | None = None  # token usage (final chunk with include_usage)
    error: dict | None = None  # in-stream error object


def parse_chunk(payload: str) -> Chunk | None:
    """Parse a data payload; None when it isn't a JSON object (relayed as-is, not counted)."""
    try:
        obj = json.loads(payload)
    except ValueError:
        return None
    if not isinstance(obj, dict):
        return None
    if isinstance(obj.get("error"), dict):
        return Chunk(error=obj["error"])
    usage = obj["usage"] if isinstance(obj.get("usage"), dict) else None
    content = None
    choices = obj.get("choices")
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        delta = choices[0].get("delta")
        if isinstance(delta, dict) and isinstance(delta.get("content"), str) and delta["content"]:
            content = delta["content"]
    return Chunk(content=content, usage=usage)


@dataclass(frozen=True)
class Usage:
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


def _count(value) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def parse_usage(usage: dict | None) -> Usage:
    """Token counts from a chunk's `usage` object; missing or malformed counts are None."""
    if not isinstance(usage, dict):
        return Usage()
    return Usage(_count(usage.get("prompt_tokens")), _count(usage.get("completion_tokens")))
