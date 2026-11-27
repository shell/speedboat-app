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
