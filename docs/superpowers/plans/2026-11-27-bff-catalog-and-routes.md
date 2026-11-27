# BFF catalog and route wiring — Implementation Plan

**Goal:** Address review findings 2c + 3e (the model catalog decides metric-label cardinality via
`label_for`/`UNKNOWN_MODEL_LABEL`; the `"other"` fallback label is defined twice), 3c (the shape of
the models response is read in the client, the models route and the catalog; the route and
`ensure_loaded` duplicate "fetch then `update(body["data"])`"), and 2d + 3b (routes use
`request.app.state` as an untyped service locator; `parse_faults(request.headers,
…settings.faults_enabled)` is repeated in two routes). Pure internal refactor.

**Spec:** this plan (derived from the bff/app re-review; no separate spec document).

## Global Constraints

- Working dir: `speedboat-app/` (git repo, branch `feat/playground`). Run tests with
  `cd bff && .venv/bin/pytest -q` (baseline 163 passing). All existing behaviour must stay green;
  adapt tests only where an internal name/signature moved, never weaken an assertion.
- Externally observable behaviour is frozen: HTTP routes, status codes and bodies (incl. `GET
  /api/models` returning the upstream body unchanged, `GET /api/config`, `/healthz`), error envelopes,
  SSE bytes, fault headers (`X-Debug-Simulate`, `X-Debug-Drop-After`) and their gating by
  `BFF_ENABLE_FAULTS`, metric names and label values (model label is the model id when the catalog
  knows it, else `"other"`; route label falls back to `"other"`), pre-created-at-0 series, log event
  names and fields (`catalog.refresh_failed`, …).
- Never log or put prompt/response text, the API key or Authorization values in logs or metric labels.
- Python 3.12, stdlib + existing deps only. No new deps.
- Imports: stdlib, third-party, local groups, each sorted.
- Commit messages: conventional style `refactor(bff): …`, each carrying the Co-Authored-By trailer
  its committing agent's harness assigns. Do not push.

---

### Task 1: The catalog answers "do I know this model?"; telemetry owns the label policy

**Problem.** `parasail/catalog.py` defines `UNKNOWN_MODEL_LABEL = "other"` and
`ModelCatalog.label_for(model)` — metric-cardinality policy inside the Parasail model list.
`obs/middleware.py` separately defines `UNMATCHED_ROUTE = "other"`. `main.py` imports
`parasail.catalog.UNKNOWN_MODEL_LABEL` to pre-create the fallback outcome series.

**Target design.**
- `bff/app/obs/metrics.py`: module constant
  `OTHER_LABEL = "other"` with a one-line comment: the fallback label value that bounds cardinality
  for any unbounded label (unknown model, unmatched route).
- `bff/app/obs/middleware.py`: `route_label` falls back to `OTHER_LABEL`; `UNMATCHED_ROUTE` removed.
- `bff/app/parasail/catalog.py`: remove `UNKNOWN_MODEL_LABEL` and `label_for`; add
  `def knows(self, model: str) -> bool` (true iff the model id is in the last loaded list). `on_model`
  callback stays as is (a neutral "model discovered" hook).
- `bff/app/chat/telemetry.py`: new
  `def model_label(model: str, *, known: bool) -> str` returning `model` if `known` else
  `OTHER_LABEL`, with a docstring saying it bounds the `model` label's cardinality to models the
  catalog lists.
- `bff/app/chat/service.py`: `StreamStats(model_label=model_label(model,
  known=self._catalog.knows(model)), …)`.
- `bff/app/main.py`: `init_outcome_series(metrics, OTHER_LABEL)` (imported from `.obs.metrics`); the
  `from .parasail.catalog import UNKNOWN_MODEL_LABEL` import is gone.

**Tests.**
- `tests/test_parasail_catalog.py`: every `label_for(x) == x` becomes `knows(x) is True`, every
  `label_for(x) == "other"` becomes `knows(x) is False` — same scenarios, same meaning.
- `tests/test_chat_telemetry.py`: `model_label` returns the id when known and `"other"` when not.
- Existing route-label tests (`test_observability_http.py`) and outcome-series tests stay green
  unchanged.
- Full suite green.

**Commit:** `refactor(bff): catalog answers knows(); telemetry owns the model label policy`.

---

### Task 2: One catalog entry point for the models response

**Problem.** `routes/models.py` calls `parasail.get_models(...)` then
`catalog.update(body["data"])`; `ModelCatalog.ensure_loaded` repeats "get_models then
`update(body["data"])`". The route therefore knows the catalog's refresh logic and the response
shape.

**Target design** (`bff/app/parasail/catalog.py`):
- `async def refresh(self, *, simulate: int | None = None) -> dict:` — fetches via
  `self._client.get_models(simulate=simulate)`, ingests `body["data"]`, returns the body unchanged.
  Errors (`ApiError`) propagate to the caller.
- `update(models)` becomes private `_ingest(models)` (same logic: skip entries without a string
  `id`, parse pricing, stamp `_loaded_at`, call `on_model` per id).
- `ensure_loaded()` keeps its TTL check and its two `except` branches (same log events/fields) but
  calls `await self.refresh()` inside the `try`.
- `bff/app/routes/models.py`: `return await request.app.state.catalog.refresh(simulate=faults.simulate)`
  — it no longer touches `app.state.parasail` or `body["data"]`. (Task 3 then moves it to `Depends`.)

**Tests.**
- `tests/test_parasail_catalog.py`: tests calling `update([...])` drive the catalog through
  `refresh()` with a `MockTransport`-backed client returning `{"data": [...]}` (or call `_ingest`
  only where a test is specifically about parsing entries — prefer `refresh`). Add: `refresh()`
  returns the upstream body unchanged and makes `knows(id)` true; `refresh()` propagates an upstream
  429 as `ApiError` (`rate_limited`) while `ensure_loaded()` swallows the same failure and logs
  `catalog.refresh_failed`.
- `tests/test_models_route.py` stays green unchanged (body pass-through, faults, counters).
- Full suite green.

**Commit:** `refactor(bff): catalog.refresh is the one way to load the model list`.

---

### Task 3: Typed `Depends()` providers instead of `app.state` lookups

**Problem.** Every route reaches into `request.app.state.<name>`, untyped; `parse_faults(
request.headers, request.app.state.settings.faults_enabled)` is duplicated in `routes/models.py` and
`routes/chat.py`; `routes/chat.py` imports `obs.request_id` directly.

**Target design.**
- New `bff/app/routes/deps.py`:

  ```python
  def get_settings(request: Request) -> Settings: return request.app.state.settings
  def get_catalog(request: Request) -> ModelCatalog: return request.app.state.catalog
  def get_chat(request: Request) -> ChatService: return request.app.state.chat
  def get_faults(request: Request, settings: SettingsDep) -> Faults:
      return parse_faults(request.headers, settings.faults_enabled)
  def get_request_id() -> str | None: return request_id_var.get()

  SettingsDep = Annotated[Settings, Depends(get_settings)]
  CatalogDep = Annotated[ModelCatalog, Depends(get_catalog)]
  ChatDep = Annotated[ChatService, Depends(get_chat)]
  FaultsDep = Annotated[Faults, Depends(get_faults)]
  RequestIdDep = Annotated[str | None, Depends(get_request_id)]
  ```

  (define the `Annotated` aliases after the functions they reference; module docstring: "Typed
  accessors for the services main.py puts on app.state; routes depend on these, never on
  app.state directly.")
- `routes/models.py`: `async def list_models(catalog: CatalogDep, faults: FaultsDep)`.
- `routes/chat.py`: `async def chat_completions(body: ChatRequest, chat: ChatDep, faults: FaultsDep,
  request_id: RequestIdDep)`; no `Request`, `parse_faults` or `obs.request_id` imports.
- `routes/meta.py`: `get_config(settings: SettingsDep)`; `/healthz` unchanged.
- No route module references `request.app.state` any more (grep `bff/app/routes/*.py` except
  `deps.py` returns nothing).
- `bff/app/main.py`: keep setting `app.state.settings`, `.catalog`, `.chat`; drop any `app.state`
  entry that nothing reads any more (check `bff/app` and `bff/tests`; keep it if a test reads it).

**Tests.**
- New `tests/test_route_deps.py`: using `app.dependency_overrides`, override `get_faults` (or
  `get_settings`) on an app from the existing test factory and show the override is honoured by a
  route (e.g. `/api/config` reflects an overridden `Settings`) — proves routes are wired through the
  providers. Plus a unit test that `get_faults` with faults disabled ignores `X-Debug-Simulate`.
- Existing route tests stay green unchanged (fault-gating, config, models, chat).
- Full suite green.

**Commit:** `refactor(bff): routes take typed Depends providers instead of app.state`.
