import time
from collections.abc import Callable

import httpx

from ..http_utils.constants import ACCEPT_HEADER, REQUEST_ID_HEADER, SSE_MEDIA_TYPE
from ..http_utils.misc import bearer_auth
from .constants import (
    CHAT_COMPLETIONS_PATH,
    DEFAULT_LIMITS,
    DEFAULT_TIMEOUT,
    ENDPOINT_CHAT,
    ENDPOINT_MODELS,
    MODELS_PATH,
    SIMULATE_QUERY_PARAM,
    STREAM_OPTIONS,
    TRANSPORT_ERROR_STATUS,
)
from .errors import normalize_upstream_error, transport_error, unexpected_models_body
from .stream import ChatStream

# Result hook: called exactly once per send with (endpoint label, status label, seconds). The status is
# the HTTP status code as a string (any status, not only TRACKED_STATUSES) or TRANSPORT_ERROR_STATUS when
# the request never produced a response. Seconds is how long Parasail took to answer: until the response
# headers for a streamed chat, until the full body for the models list; None when there was no response
# (a connect or read failure's time measures our timeout, not Parasail). A hook must not raise.
ResultHook = Callable[[str, str, float | None], None]


class ParasailClient:
    """Calls the Parasail API with a per-call API key; every failure surfaces as an ApiError."""

    @classmethod
    def create(
        cls,
        base_url: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        request_id: Callable[[], str | None] = lambda: None,
        on_result: ResultHook = lambda endpoint, status, seconds: None,
    ) -> "ParasailClient":
        """Build a client with its own httpx.AsyncClient (Parasail timeouts and pool limits);
        close it with aclose(). The limits apply to httpx's default transport, so a custom
        `transport` (tests) brings its own."""
        http = httpx.AsyncClient(
            base_url=base_url, transport=transport, timeout=DEFAULT_TIMEOUT, limits=DEFAULT_LIMITS
        )
        return cls(http, request_id=request_id, on_result=on_result)

    async def aclose(self) -> None:
        """Close the underlying HTTP client."""
        await self._client.aclose()

    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        request_id: Callable[[], str | None] = lambda: None,
        on_result: ResultHook = lambda endpoint, status, seconds: None,
    ) -> None:
        self._client = client
        self._request_id = request_id
        self._on_result = on_result

    def _headers(self, api_key: str) -> dict[str, str]:
        headers = bearer_auth(api_key)
        rid = self._request_id()
        if rid:
            headers[REQUEST_ID_HEADER] = rid
        return headers

    @staticmethod
    def _params(simulate: int | None) -> dict | None:
        return {SIMULATE_QUERY_PARAM: simulate} if simulate is not None else None

    async def _send(self, endpoint: str, request: httpx.Request, *, stream: bool) -> httpx.Response:
        """Send one request; report its result; return a 2xx response or raise a normalized ApiError.

        Non-2xx responses are read (a transport error while reading -> transport_error()), closed and
        raised via normalize_upstream_error. A streamed 2xx response is returned open; the caller owns it.
        """
        started = time.perf_counter()
        try:
            resp = await self._client.send(request, stream=stream)
        except httpx.TransportError:
            self._on_result(endpoint, TRANSPORT_ERROR_STATUS, None)
            raise transport_error()
        try:
            self._on_result(endpoint, str(resp.status_code), time.perf_counter() - started)
        except BaseException:
            await resp.aclose()
            raise
        if resp.is_success:
            return resp
        try:
            content = await resp.aread()
        except httpx.TransportError:
            raise transport_error()
        finally:
            await resp.aclose()
        raise normalize_upstream_error(resp.status_code, content)

    async def get_models(self, *, api_key: str, simulate: int | None = None) -> dict:
        request = self._client.build_request(
            "GET", MODELS_PATH, headers=self._headers(api_key), params=self._params(simulate)
        )
        resp = await self._send(ENDPOINT_MODELS, request, stream=False)
        try:
            body = resp.json()
        except ValueError:
            raise unexpected_models_body()
        if not (isinstance(body, dict) and isinstance(body.get("data"), list)):
            raise unexpected_models_body()
        return body

    async def open_chat_stream(self, body: dict, *, api_key: str, simulate: int | None = None) -> ChatStream:
        """Open a streaming chat completion; the caller owns (and must aclose) the stream.

        `body` is the validated request (model, messages, sampling params); the
        client always streams and asks for usage on the final chunk. Non-2xx
        responses are read, closed and raised as a normalized ApiError so the
        route can answer with a JSON envelope before any streaming starts.
        """
        request = self._client.build_request(
            "POST",
            CHAT_COMPLETIONS_PATH,
            json={**body, "stream": True, "stream_options": STREAM_OPTIONS},
            headers={**self._headers(api_key), ACCEPT_HEADER: SSE_MEDIA_TYPE},
            params=self._params(simulate),
        )
        return ChatStream(await self._send(ENDPOINT_CHAT, request, stream=True))
