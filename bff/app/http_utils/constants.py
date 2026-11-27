"""Generic HTTP constants: header names, media types, SSE framing, status ranges."""

REQUEST_ID_HEADER = "X-Request-ID"

# Dev-only fault injection (honored only when BFF_ENABLE_FAULTS=true).
SIMULATE_HEADER = "X-Debug-Simulate"
DROP_AFTER_HEADER = "X-Debug-Drop-After"

SSE_MEDIA_TYPE = "text/event-stream"
# Disable caching and proxy buffering (nginx honors X-Accel-Buffering) so
# tokens reach the browser as they are produced.
SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}

AUTHORIZATION_HEADER = "Authorization"
ACCEPT_HEADER = "Accept"

# Field prefix of an SSE data line (the space after the colon is optional).
SSE_DATA_PREFIX = b"data:"

# Status codes that denote an error response (4xx and 5xx).
HTTP_ERROR_MIN = 400
HTTP_ERROR_MAX = 599
