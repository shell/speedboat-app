from fastapi import APIRouter, Request

router = APIRouter()


@router.get("/api/models")
async def list_models(request: Request):
    body = await request.app.state.upstream.get_models()
    request.app.state.catalog.update(body["data"])
    return body
