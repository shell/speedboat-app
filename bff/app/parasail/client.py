from collections.abc import Callable

import httpx

from ..http_utils.constants import ACCEPT_HEADER, REQUEST_ID_HEADER, SSE_MEDIA_TYPE
from ..http_utils.misc import bearer_auth
from .constants import (
    CHAT_COMPLETIONS_PATH,
    ENDPOINT_CHAT,
    ENDPOINT_MODELS,
    MODELS_PATH,
    SIMULATE_QUERY_PARAM,
    STREAM_OPTIONS,
    TRANSPORT_ERROR_STATUS,
)
from .errors import normalize_upstream_error, transport_error, unexpected_models_body
from .stream import ChatStream

ResultHook = Callable[[str, str], None]  # (endpoint label, status label)


class ParasailClient:
    """Calls the Parasail API with the server-held key; every failure surfaces as an ApiError."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        api_key: str,
        *,
        request_id: Callable[[], str | None] = lambda: None,
        on_result: ResultHook = lambda endpoint, status: None,
    ) -> None:
        self._client = client
        self._api_key = api_key
        self._request_id = request_id
        self._on_result = on_result

    def _headers(self) -> dict[str, str]:
        headers = bearer_auth(self._api_key)
        rid = self._request_id()
        if rid:
            headers[REQUEST_ID_HEADER] = rid
        return headers

    @staticmethod
    def _params(simulate: int | None) -> dict | None:
        return {SIMULATE_QUERY_PARAM: simulate} if simulate is not None else None

    async def get_models(self, *, simulate: int | None = None) -> dict:
        try:
            resp = await self._client.get(MODELS_PATH, headers=self._headers(), params=self._params(simulate))
        except httpx.TransportError:
            self._on_result(ENDPOINT_MODELS, TRANSPORT_ERROR_STATUS)
            raise transport_error()
        self._on_result(ENDPOINT_MODELS, str(resp.status_code))
        if not resp.is_success:
            raise normalize_upstream_error(resp.status_code, resp.content)
        try:
            body = resp.json()
        except ValueError:
            raise unexpected_models_body()
        if not (isinstance(body, dict) and isinstance(body.get("data"), list)):
            raise unexpected_models_body()
        return body

    async def open_chat_stream(self, body: dict, *, simulate: int | None = None) -> ChatStream:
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
            headers={**self._headers(), ACCEPT_HEADER: SSE_MEDIA_TYPE},
            params=self._params(simulate),
        )
        try:
            resp = await self._client.send(request, stream=True)
        except httpx.TransportError:
            self._on_result(ENDPOINT_CHAT, TRANSPORT_ERROR_STATUS)
            raise transport_error()
        self._on_result(ENDPOINT_CHAT, str(resp.status_code))
        if resp.is_success:
            return ChatStream(resp)
        try:
            content = await resp.aread()
        except httpx.TransportError:
            raise transport_error()
        finally:
            await resp.aclose()
        raise normalize_upstream_error(resp.status_code, content)
