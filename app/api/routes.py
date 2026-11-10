"""API 路由。"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.health import check_health
from app.api.schemas import HealthResponse
from app.config import Settings, get_settings

router = APIRouter()


@router.get("/health", response_model=HealthResponse, tags=["system"])
def health(settings: Settings = Depends(get_settings)) -> HealthResponse:
    return check_health(settings)
