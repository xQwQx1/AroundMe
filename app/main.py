"""FastAPI 应用入口。

启动：uvicorn app.main:app --reload
"""

from __future__ import annotations

from fastapi import FastAPI

from app.api.routes import router
from app.config import get_settings


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title=settings.app_name, version=settings.app_version)
    app.include_router(router)
    return app


app = create_app()
