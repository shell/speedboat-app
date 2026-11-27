"""The org's Parasail key: any member sees its metadata, only admins replace or revoke it."""

import dataclasses

from fastapi import APIRouter, Response
from pydantic import BaseModel, Field

from ..errors import ApiError, ErrorType
from ..keys.service import KEY_PATTERN, KeyMeta
from .deps import AdminDep, IdentityDep, OrgKeysDep

router = APIRouter(prefix="/api/org/key")


class PutKeyBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    secret: str = Field(max_length=512)


def _json(meta: KeyMeta | None) -> dict:
    return {"key": dataclasses.asdict(meta) if meta else None}


@router.get("")
async def get_key(identity: IdentityDep, service: OrgKeysDep):
    return _json(await service.active(identity))


@router.put("")
async def put_key(body: PutKeyBody, identity: AdminDep, service: OrgKeysDep):
    secret = body.secret.strip()
    if not KEY_PATTERN.fullmatch(secret):
        raise ApiError(ErrorType.INVALID_REQUEST, 400, "Expected a key like psk-<access>-<secret>.", False)
    return _json(await service.replace(identity, name=body.name, secret=secret))


@router.delete("", status_code=204)
async def delete_key(identity: AdminDep, service: OrgKeysDep):
    await service.revoke(identity)
    return Response(status_code=204)
