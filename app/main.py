"""FastAPI 应用入口。

启动：uvicorn app.main:app --reload
"""

from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api.routes import router
from app.application.curation import expire_past_events
from app.application.errors import (
    DatabaseNotReadyError,
    GeocodingError,
    GeocodingUnavailableError,
    LocationNotFoundError,
    RouteError,
    RouteUnavailableError,
    VenueNotFoundError,
    VenueSearchError,
    VenueServiceUnavailableError,
    WebSearchError,
    WebSearchUnavailableError,
)
from app.config import get_settings
from app.domain.errors import DomainValidationError
from app.llm.errors import LlmError
from app.logging import (
    configure_logging,
    new_request_id,
    reset_request_id,
    set_request_id,
)

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """启动时顺手把已结束的活动标成过期。

    服务一跑就是几天，光靠手动 refresh 会让“昨天的活动”继续出现在搜索结果里。
    测试环境（AROUNDME_ENV=test）跳过，避免测试数据被时间规则影响。
    """
    settings = get_settings()
    # 放在 startup 而不是 import 时配置：import 阶段测试还没设好环境变量，
    # 会在仓库里误生成 logs/ 文件。
    configure_logging(settings)
    logger.info(
        "api startup db=%s city=%s llm=%s",
        settings.database_path,
        settings.city.name,
        bool(settings.enable_llm and settings.llm_api_key),
    )
    if settings.env != "test":
        try:
            expire_past_events(settings.database_path)
        except Exception:  # noqa: BLE001 - 启动清理失败不该阻止服务启动
            logger.warning("expire_past_events failed", exc_info=True)
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name, version=settings.app_version, lifespan=lifespan
    )

    @app.middleware("http")
    async def _request_context(request: Request, call_next):
        """每个请求一个 request_id：日志、响应头、排查时都对得上。"""
        request_id = new_request_id()
        token = set_request_id(request_id)
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            latency_ms = (time.perf_counter() - started) * 1000
            logger.exception(
                "http %s %s failed %.0fms", request.method, request.url.path, latency_ms
            )
            raise
        else:
            latency_ms = (time.perf_counter() - started) * 1000
            response.headers["X-Request-Id"] = request_id
            logger.info(
                "http %s %s -> %d %.0fms",
                request.method,
                request.url.path,
                response.status_code,
                latency_ms,
            )
            return response
        finally:
            reset_request_id(token)

    app.include_router(router)

    # 把两类异常统一翻译成 HTTP 响应，路由里就不用到处写 try/except。
    @app.exception_handler(DatabaseNotReadyError)
    async def _database_not_ready(
        _request: Request, exc: DatabaseNotReadyError
    ) -> JSONResponse:
        return JSONResponse(status_code=503, content={"detail": str(exc)})

    # 没配地图 key：是服务端配置问题，用 503 而不是 400。
    @app.exception_handler(GeocodingUnavailableError)
    async def _geocoding_unavailable(
        _request: Request, exc: GeocodingUnavailableError
    ) -> JSONResponse:
        return JSONResponse(status_code=503, content={"detail": str(exc)})

    # 地址没解析出结果：用户改一下输入即可，用 404 区分于上游故障。
    @app.exception_handler(LocationNotFoundError)
    async def _location_not_found(
        _request: Request, exc: LocationNotFoundError
    ) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    # 地图服务自身出错（key 无效、网络、格式），按上游故障处理。
    @app.exception_handler(GeocodingError)
    async def _geocoding_error(
        _request: Request, exc: GeocodingError
    ) -> JSONResponse:
        return JSONResponse(status_code=502, content={"detail": str(exc)})

    @app.exception_handler(DomainValidationError)
    async def _domain_validation(
        _request: Request, exc: DomainValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={"detail": f"{exc.field}: {exc.message}"},
        )

    # 场地搜索的三类失败：没配 key → 503；没搜到 → 404；上游出错 → 502。
    @app.exception_handler(VenueServiceUnavailableError)
    async def _venue_unavailable(
        _request: Request, exc: VenueServiceUnavailableError
    ) -> JSONResponse:
        return JSONResponse(status_code=503, content={"detail": str(exc)})

    @app.exception_handler(VenueNotFoundError)
    async def _venue_not_found(
        _request: Request, exc: VenueNotFoundError
    ) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @app.exception_handler(VenueSearchError)
    async def _venue_error(
        _request: Request, exc: VenueSearchError
    ) -> JSONResponse:
        return JSONResponse(status_code=502, content={"detail": str(exc)})

    @app.exception_handler(WebSearchUnavailableError)
    async def _web_unavailable(
        _request: Request, exc: WebSearchUnavailableError
    ) -> JSONResponse:
        return JSONResponse(status_code=503, content={"detail": str(exc)})

    @app.exception_handler(WebSearchError)
    async def _web_error(
        _request: Request, exc: WebSearchError
    ) -> JSONResponse:
        return JSONResponse(status_code=502, content={"detail": str(exc)})

    @app.exception_handler(RouteUnavailableError)
    async def _route_unavailable(
        _request: Request, exc: RouteUnavailableError
    ) -> JSONResponse:
        return JSONResponse(status_code=503, content={"detail": str(exc)})

    @app.exception_handler(RouteError)
    async def _route_error(
        _request: Request, exc: RouteError
    ) -> JSONResponse:
        return JSONResponse(status_code=502, content={"detail": str(exc)})

    # 502：上游 LLM 出错，不是客户端的错，也不是本服务的 bug。
    @app.exception_handler(LlmError)
    async def _llm_error(_request: Request, exc: LlmError) -> JSONResponse:
        return JSONResponse(status_code=502, content={"detail": str(exc)})

    return app


app = create_app()
