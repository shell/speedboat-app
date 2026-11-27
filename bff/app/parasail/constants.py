"""Parasail API specifics: endpoints, defaults, wire markers and pricing units."""

import httpx

# Endpoint suffixes. The real API serves them under /api/v1/openai, which is
# absorbed into PARASAIL_BASE_URL, so the same paths work against the mock.
MODELS_PATH = "/v1/models"
CHAT_COMPLETIONS_PATH = "/v1/chat/completions"

# Local mock defaults (overridden by PARASAIL_BASE_URL / PARASAIL_API_KEY).
DEFAULT_BASE_URL = "http://localhost:3001"
DEFAULT_API_KEY = "psk-mock-mockkey"

# The read timeout doubles as the mid-stream stall detector.
DEFAULT_TIMEOUT = httpx.Timeout(connect=5, read=30, write=10, pool=5)

# Upstream connection pool, per process. HTTP/1.1, so each open chat stream holds one
# connection for its whole duration: max_connections caps concurrent upstream requests.
# Request max_connections+1 waits DEFAULT_TIMEOUT.pool for a free connection, then fails
# as upstream_unreachable (504, retryable).
DEFAULT_LIMITS = httpx.Limits(max_connections=100, max_keepalive_connections=20, keepalive_expiry=5)

# Mock-only error injection, forwarded from the dev fault headers.
SIMULATE_QUERY_PARAM = "_simulate"

# Labels for upstream_requests_total{endpoint, status}. These are the labels the client
# reports; the app pre-creates the statuses (via obs.metrics.upstream_result_counter)
# so alerts see the first 401/429/5xx as a 0 -> 1 step.
ENDPOINT_MODELS = "models"
ENDPOINT_CHAT = "chat"
ENDPOINTS = (ENDPOINT_MODELS, ENDPOINT_CHAT)
TRANSPORT_ERROR_STATUS = "error"
TRACKED_STATUSES = ("200", "401", "403", "404", "429", "500", "502", "503", "504", TRANSPORT_ERROR_STATUS)

# OpenAI-compatible streaming: terminal payload, and the option that makes the
# final chunk carry token usage.
STREAM_DONE = "[DONE]"
STREAM_OPTIONS = {"include_usage": True}

# How long the model catalog (ids + pricing) is trusted before a refetch.
CATALOG_TTL_S = 300

# Model pricing is quoted per million tokens.
TOKENS_PER_MTOK = 1_000_000
