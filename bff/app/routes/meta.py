from fastapi import APIRouter

from ..dashboard import build_dashboard_url
from .deps import SettingsDep

router = APIRouter()


@router.get("/api/config")
async def get_config(s: SettingsDep):
    return {
        "faults_enabled": s.faults_enabled,
        "dashboard_url": build_dashboard_url(s.prometheus_public_url) if s.prometheus_public_url else None,
    }

@router.get("/healthz")
async def healthz():
    return {"status": "ok"}