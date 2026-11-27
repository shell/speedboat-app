from fastapi import APIRouter, Request

from ..faults import parse_faults

router = APIRouter()


@router.get("/api/models")
async def list_models(request: Request):
    faults = parse_faults(request.headers, request.app.state.settings.faults_enabled)
    body = await request.app.state.parasail.get_models(simulate=faults.simulate)
    request.app.state.catalog.update(body["data"])
    return body
