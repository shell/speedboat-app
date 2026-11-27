"""HTTP header names and media types shared across the BFF."""

REQUEST_ID_HEADER = "X-Request-ID"

# Dev-only fault injection (honored only when BFF_ENABLE_FAULTS=true).
SIMULATE_HEADER = "X-Debug-Simulate"
DROP_AFTER_HEADER = "X-Debug-Drop-After"

SSE_MEDIA_TYPE = "text/event-stream"
# Disable caching and proxy buffering (nginx honors X-Accel-Buffering) so
# tokens reach the browser as they are produced.
SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
