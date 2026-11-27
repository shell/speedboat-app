"""Typed accessors for the services main.py puts on app.state; routes depend on these, never on app.state directly."""

from typing import Annotated

from fastapi import Depends, Request

from ..chat.service import ChatService
from ..faults import Faults, parse_faults
from ..obs.request_id import request_id_var
from ..parasail import ModelCatalog
from ..settings import Settings


async def get_settings(request: Request) -> Settings:
    return request.app.state.settings


async def get_catalog(request: Request) -> ModelCatalog:
    return request.app.state.catalog


async def get_chat(request: Request) -> ChatService:
    return request.app.state.chat


SettingsDep = Annotated[Settings, Depends(get_settings)]
CatalogDep = Annotated[ModelCatalog, Depends(get_catalog)]
ChatDep = Annotated[ChatService, Depends(get_chat)]


async def get_faults(request: Request, settings: SettingsDep) -> Faults:
    return parse_faults(request.headers, settings.faults_enabled)


async def get_request_id() -> str | None:
    return request_id_var.get()


FaultsDep = Annotated[Faults, Depends(get_faults)]
RequestIdDep = Annotated[str | None, Depends(get_request_id)]
