import httpx

from .errors import normalize_upstream_error, transport_error
from .obs.metrics import Metrics
from .request_id import request_id_var


class UpstreamClient:
    def __init__(self, client: httpx.AsyncClient, api_key: str, metrics: Metrics):
        self._client = client
        self._api_key = api_key
        self._metrics = metrics

    def _headers(self) -> dict[str, str]:
        headers = {"Authorization": f"Bearer {self._api_key}"}
        rid = request_id_var.get()
        if rid:
            headers["X-Request-ID"] = rid
        return headers

    async def get_models(self, *, simulate: int | None = None) -> dict:
        params = {"_simulate": simulate} if simulate is not None else None
        try:
            resp = await self._client.get("/v1/models", headers=self._headers(), params=params)
        except httpx.TransportError:
            self._metrics.upstream_requests.labels(endpoint="models", status="error").inc()
            raise transport_error()
        self._metrics.upstream_requests.labels(endpoint="models", status=str(resp.status_code)).inc()
        if not resp.is_success:
            raise normalize_upstream_error(resp.status_code, resp.content)
        return resp.json()
