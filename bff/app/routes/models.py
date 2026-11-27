from fastapi import APIRouter, Request

from ..faults import parse_faults

router = APIRouter()


@router.get("/api/models")
async def list_models(request: Request):
    faults = parse_faults(request.headers, request.app.state.settings.faults_enabled)
    return await request.app.state.catalog.refresh(simulate=faults.simulate)
