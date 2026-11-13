"""FastAPI 应用入口。

启动：uvicorn app.main:app --reload
"""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api.routes import router
from app.application.errors import DatabaseNotReadyError
from app.config import get_settings
from app.domain.errors import DomainValidationError


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title=settings.app_name, version=settings.app_version)
    app.include_router(router)

    # 把两类异常统一翻译成 HTTP 响应，路由里就不用到处写 try/except。
    @app.exception_handler(DatabaseNotReadyError)
    async def _database_not_ready(
        _request: Request, exc: DatabaseNotReadyError
    ) -> JSONResponse:
        return JSONResponse(status_code=503, content={"detail": str(exc)})

    @app.exception_handler(DomainValidationError)
    async def _domain_validation(
        _request: Request, exc: DomainValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={"detail": f"{exc.field}: {exc.message}"},
        )

    return app


app = create_app()
