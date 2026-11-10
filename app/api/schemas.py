"""API 的请求与响应模型。

这些模型只负责 HTTP 边界上的校验和序列化，不参与业务规则。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    app: str
    version: str
    city: str
    city_code: str
    database: Literal["ok", "missing", "error"]
    event_count: int
    schema_version: str | None = None
    detail: str | None = None
