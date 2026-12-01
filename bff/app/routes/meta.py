from fastapi import APIRouter

from ..obs.dashboard import build_dashboard_url, parasail_panels, service_panels
from .chat import CHAT_COMPLETIONS_ROUTE
from .deps import SettingsDep

router = APIRouter()


@router.get("/api/config")
async def get_config(s: SettingsDep):
    base = s.prometheus_public_url
    return {
        "faults_enabled": s.faults_enabled,
        "dashboard_url": build_dashboard_url(base, service_panels(CHAT_COMPLETIONS_ROUTE)) if base else None,
        "parasail_dashboard_url": build_dashboard_url(base, parasail_panels()) if base else None,
    }


@router.get("/healthz")
async def healthz():
    return {"status": "ok"}