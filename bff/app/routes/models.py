from fastapi import APIRouter

from .deps import CatalogsDep, FaultsDep, IdentityDep, OrgKeyDep

router = APIRouter()


@router.get("/api/models")
async def list_models(identity: IdentityDep, catalogs: CatalogsDep, key: OrgKeyDep, faults: FaultsDep):
    return await catalogs.for_key(key).refresh(simulate=faults.simulate)
