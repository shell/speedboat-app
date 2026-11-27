from collections.abc import Mapping
from dataclasses import dataclass

from .http_utils.misc import is_error_status

# Dev-only fault injection (honored only when BFF_ENABLE_FAULTS=true).
SIMULATE_HEADER = "X-Debug-Simulate"
DROP_AFTER_HEADER = "X-Debug-Drop-After"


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
    simulate = _int(headers.get(SIMULATE_HEADER))
    drop_after = _int(headers.get(DROP_AFTER_HEADER))
    return Faults(
        simulate if is_error_status(simulate) else None,
        drop_after if drop_after is not None and drop_after >= 0 else None,
    )
