from fastapi import APIRouter

from .deps import CatalogDep, FaultsDep

router = APIRouter()


@router.get("/api/models")
async def list_models(catalog: CatalogDep, faults: FaultsDep):
    return await catalog.refresh(simulate=faults.simulate)
