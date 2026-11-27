"""Server-Sent Events (text/event-stream) parsing and encoding."""

from .constants import SSE_DATA_PREFIX


class SseParser:
    """Incremental parser for a text/event-stream body.

    `feed` returns the `data:` payloads of every event completed by the chunk.
    Other fields (`event:`, `id:`, `retry:`) and comment lines are ignored.
    """

    def __init__(self) -> None:
        self._buf = b""

    def feed(self, chunk: bytes) -> list[str]:
        # Normalizing the whole retained buffer handles a \r\n split across chunks.
        self._buf = (self._buf + chunk).replace(b"\r\n", b"\n")
        *events, self._buf = self._buf.split(b"\n\n")
        out = []
        for event in events:
            data = [
                line[len(SSE_DATA_PREFIX):].removeprefix(b" ")
                for line in event.split(b"\n")
                if line.startswith(SSE_DATA_PREFIX)
            ]
            if data:
                out.append(b"\n".join(data).decode("utf-8", errors="replace"))
        return out


def encode_data_event(payload: str) -> bytes:
    """Encode `payload` as one SSE event: a `data:` line per payload line, then a blank line."""
    return b"".join(SSE_DATA_PREFIX + b" " + line.encode() + b"\n" for line in payload.split("\n")) + b"\n"
