"""API 的请求与响应模型。

这些模型只负责 HTTP 边界上的校验和序列化，不参与业务规则。
真正的业务校验仍在领域层，这里只是“第一道门”。

约定：
- 金额对外用“元”（用户能直接理解），内部一律存“分”。
- 时间对外用带时区的 ISO 8601 字符串（UTC），由客户端换算成本地时间。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator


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


class SearchRequest(BaseModel):
    """一次搜索请求。中心点不传就用城市中心，带画像时用画像默认值。"""

    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)
    radius_km: float | None = Field(default=None, ge=0.5, le=50)
    interests: list[str] = Field(default_factory=list, max_length=20)
    budget_max_yuan: float | None = Field(default=None, ge=0)
    days: int | None = Field(default=None, ge=1, le=365)
    limit: int = Field(default=10, ge=1, le=100)
    profile_id: str | None = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def _center_must_be_complete(self) -> SearchRequest:
        if (self.lat is None) != (self.lng is None):
            raise ValueError("lat 和 lng 必须同时提供，或同时省略")
        return self


class SourceRef(BaseModel):
    """一条来源证据。前端可以据此展示“原文链接”。"""

    source_id: str
    external_id: str | None = None
    source_url: str | None = None


class TrustOut(BaseModel):
    score: int
    level: Literal["A", "B", "C", "D"]
    reasons: list[str] = Field(default_factory=list)


class SearchStats(BaseModel):
    """搜索漏斗：候选多少、命中多少、各自因为什么被排除。"""

    candidates: int
    matched: int
    excluded_status: int
    excluded_no_geo: int
    excluded_distance: int
    excluded_price: int
    excluded_time: int


class SearchItem(BaseModel):
    id: str
    title: str
    summary: str
    category: str | None = None
    start_at: datetime
    end_at: datetime | None = None
    venue_name: str | None = None
    address: str | None = None
    district: str | None = None
    lat: float | None = None
    lng: float | None = None
    price_min_cents: int
    price_max_cents: int | None = None
    currency: str
    is_free: bool
    tags: list[str] = Field(default_factory=list)
    trust: TrustOut | None = None
    distance_km: float
    score: float
    matched_tags: list[str] = Field(default_factory=list)
    sources: list[SourceRef] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)
    components: dict[str, float] = Field(default_factory=dict)


class SearchResponse(BaseModel):
    city: str
    count: int
    items: list[SearchItem]
    stats: SearchStats


class EventDetail(BaseModel):
    id: str
    title: str
    summary: str
    category: str | None = None
    start_at: datetime
    end_at: datetime | None = None
    timezone: str
    venue_name: str | None = None
    address: str | None = None
    city: str
    district: str | None = None
    lat: float | None = None
    lng: float | None = None
    price_min_cents: int
    price_max_cents: int | None = None
    currency: str
    is_free: bool
    booking_url: str | None = None
    organizer: str | None = None
    image_url: str | None = None
    tags: list[str] = Field(default_factory=list)
    status: str
    trust: TrustOut | None = None
    sources: list[SourceRef] = Field(default_factory=list)


class SourceOut(BaseModel):
    id: str
    name: str
    kind: str
    reliability_prior: float
    enabled: bool
    event_count: int
    last_ok_at: datetime | None = None
    consecutive_failures: int = 0
    status: Literal["ok", "degraded", "open"] = "ok"


class SourceListResponse(BaseModel):
    count: int
    items: list[SourceOut]


class TagOut(BaseModel):
    tag: str
    event_count: int


class TagListResponse(BaseModel):
    count: int
    items: list[TagOut]


class ParseRequest(BaseModel):
    """一句话搜索：用户用自然语言描述想要的活动。"""

    text: str = Field(min_length=1, max_length=500)


class ParsedQueryOut(BaseModel):
    """解析出的条件。没提到的字段保持 None，交给客户端补默认值。"""

    interests: list[str] = Field(default_factory=list)
    radius_km: float | None = None
    budget_max_yuan: float | None = None
    days: int | None = None
    lat: float | None = None
    lng: float | None = None


class ParseResponse(BaseModel):
    source: Literal["llm", "rules"]
    query: ParsedQueryOut
    warnings: list[str] = Field(default_factory=list)


class ExtractRequest(BaseModel):
    """粘贴一段活动介绍，抽取成结构化活动（只预览，不入库）。"""

    text: str = Field(min_length=1, max_length=5000)


class ExtractedEventOut(BaseModel):
    title: str
    summary: str
    start_at: datetime
    end_at: datetime | None = None
    venue_name: str | None = None
    address: str | None = None
    city: str | None = None
    price_min_cents: int
    price_max_cents: int | None = None
    is_free: bool
    tags: list[str] = Field(default_factory=list)
    booking_url: str | None = None
    organizer: str | None = None
    confidence: float


class ExtractResponse(BaseModel):
    source: Literal["llm"]
    event: ExtractedEventOut
    warnings: list[str] = Field(default_factory=list)


class AgentRequest(BaseModel):
    """Agent 模式：把一句话交给会多步决策的助手。"""

    question: str = Field(min_length=1, max_length=500)


class AgentTraceOut(BaseModel):
    """一次工具调用的公开记录。参数和结果摘要都保留，便于排查。"""

    step: int
    tool: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    status: str
    summary: str
    latency_ms: int


class AgentResponse(BaseModel):
    mode: Literal["agent", "fallback"]
    answer: str
    items: list[SearchItem] = Field(default_factory=list)
    shortlist: list[str] = Field(default_factory=list)
    trace: list[AgentTraceOut] = Field(default_factory=list)
    stopped_reason: str | None = None
    steps: int
    tokens: int


class ProfileOut(BaseModel):
    id: str
    home_lat: float | None = None
    home_lng: float | None = None
    interests: dict[str, float] = Field(default_factory=dict)
    budget_level: str
    default_radius_km: float


class FeedbackRequest(BaseModel):
    profile_id: str = Field(min_length=1, max_length=64)
    event_id: str = Field(min_length=1, max_length=100)
    action: Literal["click", "save", "hide", "visit"]


class FeedbackResponse(BaseModel):
    profile: ProfileOut
    action: str
    event_id: str
