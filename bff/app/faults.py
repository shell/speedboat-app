from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class Faults:
    simulate: int | None
    drop_after: int | None


def _int(raw: str | None) -> int | None:
    try:
        return int(raw) if raw is not None else None
    except ValueError:
        return None


def parse_faults(headers: Mapping[str, str], enabled: bool) -> Faults:
    """Dev-only fault injection headers; ignored unless faults are enabled."""
    if not enabled:
        return Faults(None, None)
    simulate = _int(headers.get("X-Debug-Simulate"))
    drop_after = _int(headers.get("X-Debug-Drop-After"))
    return Faults(
        simulate if simulate is not None and 400 <= simulate <= 599 else None,
        drop_after if drop_after is not None and drop_after >= 0 else None,
    )
