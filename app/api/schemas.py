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
    venue_count: int = 0
    schema_version: str | None = None
    detail: str | None = None


class SearchRequest(BaseModel):
    """一次搜索请求。中心点不传就用城市中心，带画像时用画像默认值。

    location_text（例如“珠江新城”）与 lat/lng 互斥：
    文本地点由服务端地理编码成坐标，客户端不需要自己算。
    """

    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)
    location_text: str | None = Field(default=None, max_length=120)
    radius_km: float | None = Field(default=None, ge=0.5, le=50)
    interests: list[str] = Field(default_factory=list, max_length=20)
    budget_max_yuan: float | None = Field(default=None, ge=0)
    days: int | None = Field(default=None, ge=1, le=365)
    limit: int = Field(default=10, ge=1, le=100)
    # distance=距离优先、兴趣次之；relevance=综合得分（原来那套八分量）
    sort: Literal["distance", "relevance"] = "distance"
    profile_id: str | None = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def _center_must_be_complete(self) -> "SearchRequest":
        if (self.lat is None) != (self.lng is None):
            raise ValueError("lat 和 lng 必须同时提供，或同时省略")

        if self.location_text is not None:
            self.location_text = self.location_text.strip() or None

        if self.location_text is not None and self.lat is not None:
            raise ValueError("location_text 与 lat/lng 只能二选一")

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
    # 用文本地点搜索时回填解析出的地址，方便客户端提示“按 XX 搜索”。
    location_label: str | None = None
    # 实际使用的圆心，客户端可以直接拿来画地图。
    center_lat: float | None = None
    center_lng: float | None = None
    sort: Literal["distance", "relevance"] = "distance"


class GeocodeRequest(BaseModel):
    """把一句地点文本解析成坐标，供搜索框先确认再搜。"""

    text: str = Field(min_length=1, max_length=120)


class GeocodeResponse(BaseModel):
    query: str
    lat: float
    lng: float
    formatted_address: str | None = None
    district: str | None = None
    source: Literal["cache", "provider"]
    provider: str | None = None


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


class ChatRequest(BaseModel):
    """多轮对话：带 session_id 就能接着上一轮聊。

    lat/lng/location_label 是界面上当前选中的定位（浏览器定位、选区域或粘贴坐标）。
    Agent 拿到它之后就能回答“我现在在哪”，也能直接以它为圆心，
    不必再让模型猜坐标——猜错正是“定位明明在番禺却从越秀找”的原因。
    """

    message: str = Field(min_length=1, max_length=500)
    session_id: str | None = Field(default=None, max_length=64)
    # 是否允许 Agent 调用 web_search（需要 Tavily key）。
    allow_web: bool = False
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)
    location_label: str | None = Field(default=None, max_length=80)
    # 侧边栏里手填的出发地点（还没解析成坐标），交给 Agent 自己 resolve。
    location_text: str | None = Field(default=None, max_length=120)
    # 读长期记忆/反馈画像用；不传就当 demo-user。
    profile_id: str | None = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def _center_must_be_complete(self) -> "ChatRequest":
        if (self.lat is None) != (self.lng is None):
            raise ValueError("lat 和 lng 必须同时提供，或同时省略")
        if self.location_label is not None:
            self.location_label = self.location_label.strip() or None
        if self.location_text is not None:
            self.location_text = self.location_text.strip() or None
        return self


class ChatMessageOut(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class ReplanOut(BaseModel):
    """一次重规划：为什么又查了一遍，以及评审建议的下一步。"""

    round: int
    problems: list[str] = Field(default_factory=list)
    hint: str = ""
    plan: list[str] = Field(default_factory=list)


class ChatHistoryResponse(BaseModel):
    session_id: str
    messages: list[ChatMessageOut] = Field(default_factory=list)


class ChatPlaceOut(BaseModel):
    name: str
    category: str
    distance_km: float
    address: str | None = None
    district: str | None = None
    tel: str | None = None
    lat: float
    lng: float
    map_url: str | None = None


class ChatResponse(BaseModel):
    session_id: str
    answer: str
    mode: Literal["agent", "fallback"]
    items: list[SearchItem] = Field(default_factory=list)
    places: list[ChatPlaceOut] = Field(default_factory=list)
    plan: list[str] = Field(default_factory=list)
    replans: list[ReplanOut] = Field(default_factory=list)
    trace: list[AgentTraceOut] = Field(default_factory=list)
    steps: int
    tokens: int


class ResearchRequest(BaseModel):
    """研究模式：LLM 扩词召回 + 逐条评判。中心点规则同 SearchRequest。"""

    question: str = Field(min_length=1, max_length=500)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)
    location_text: str | None = Field(default=None, max_length=120)
    radius_km: float | None = Field(default=None, ge=0.5, le=50)
    budget_max_yuan: float | None = Field(default=None, ge=0)
    days: int | None = Field(default=None, ge=1, le=365)
    limit: int = Field(default=10, ge=1, le=30)
    profile_id: str | None = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def _center_must_be_complete(self) -> "ResearchRequest":
        if (self.lat is None) != (self.lng is None):
            raise ValueError("lat 和 lng 必须同时提供，或同时省略")
        if self.location_text is not None:
            self.location_text = self.location_text.strip() or None
        if self.location_text is not None and self.lat is not None:
            raise ValueError("location_text 与 lat/lng 只能二选一")
        return self


class ResearchItemOut(SearchItem):
    """普通搜索结果 + 评判结果。judged=False 时三个字段都是 None。"""

    relevance: float | None = None
    verdict: str | None = None
    judge_reason: str | None = None


class ResearchResponse(BaseModel):
    mode: Literal["llm", "rules"]
    count: int
    items: list[ResearchItemOut]
    expanded_terms: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    judged: bool = False
    location_label: str | None = None
    center_lat: float | None = None
    center_lng: float | None = None


class WebResearchRequest(BaseModel):
    """联网找线索：搜索 + LLM 抽取，不写入活动库。"""

    question: str = Field(min_length=1, max_length=300)
    max_results: int = Field(default=5, ge=1, le=10)


class WebLeadOut(BaseModel):
    title: str
    start_at: datetime | None = None
    end_at: datetime | None = None
    venue_name: str | None = None
    address: str | None = None
    price_text: str | None = None
    summary: str = ""
    booking_url: str | None = None
    source_title: str
    source_url: str
    confidence: float


class WebResearchResponse(BaseModel):
    mode: Literal["tavily"]
    count: int
    leads: list[WebLeadOut] = Field(default_factory=list)
    queries: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    results_count: int = 0


class RouteRequest(BaseModel):
    """路线规划：起终点可以给地点文本，也可以给坐标。"""

    origin_text: str | None = Field(default=None, max_length=120)
    origin_lat: float | None = Field(default=None, ge=-90, le=90)
    origin_lng: float | None = Field(default=None, ge=-180, le=180)
    destination_text: str | None = Field(default=None, max_length=120)
    destination_lat: float | None = Field(default=None, ge=-90, le=90)
    destination_lng: float | None = Field(default=None, ge=-180, le=180)
    mode: Literal["walking", "bicycling", "driving"] = "walking"

    @model_validator(mode="after")
    def _check_endpoints(self) -> "RouteRequest":
        for prefix in ("origin", "destination"):
            lat = getattr(self, f"{prefix}_lat")
            lng = getattr(self, f"{prefix}_lng")
            text = getattr(self, f"{prefix}_text")
            if (lat is None) != (lng is None):
                raise ValueError(f"{prefix}_lat 和 {prefix}_lng 必须同时提供")
            if lat is None and not text:
                raise ValueError(f"{prefix} 需要地点文本或坐标")
        return self


class RoutePointOut(BaseModel):
    lat: float
    lng: float
    label: str


class RouteStepOut(BaseModel):
    instruction: str
    distance_m: int
    duration_s: int


class RouteResponse(BaseModel):
    mode: str
    mode_label: str
    distance_km: float
    duration_min: float
    origin: RoutePointOut
    destination: RoutePointOut
    steps: list[RouteStepOut] = Field(default_factory=list)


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


class ManualEventRequest(BaseModel):
    """手动入库：LLM 抽取或人工整理后，确认无误再写库。"""

    title: str = Field(min_length=1, max_length=200)
    start_at: datetime
    end_at: datetime | None = None
    summary: str = Field(default="", max_length=2000)
    venue_name: str | None = Field(default=None, max_length=200)
    address: str | None = Field(default=None, max_length=300)
    city: str | None = Field(default=None, max_length=50)
    price_min_cents: int = Field(default=0, ge=0)
    price_max_cents: int | None = Field(default=None, ge=0)
    is_free: bool = False
    tags: list[str] = Field(default_factory=list, max_length=10)
    booking_url: str | None = Field(default=None, max_length=500)
    organizer: str | None = Field(default=None, max_length=200)
    source_url: str | None = Field(default=None, max_length=500)
    # 用于地理编码；不填就依次尝试 address、venue_name。
    location_text: str | None = Field(default=None, max_length=120)

    @model_validator(mode="after")
    def _end_not_before_start(self) -> "ManualEventRequest":
        if self.end_at is not None and self.end_at < self.start_at:
            raise ValueError("结束时间不能早于开始时间")
        return self


class ManualEventResponse(BaseModel):
    event_id: str
    created: bool
    merged: bool
    geocoded: bool


class VenueQueryRequest(BaseModel):
    """找附近场地。中心点规则和 SearchRequest 一致：文本与经纬度二选一。"""

    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)
    location_text: str | None = Field(default=None, max_length=120)
    radius_km: float = Field(default=5.0, ge=0.5, le=30)
    categories: list[str] = Field(default_factory=list, max_length=15)
    limit: int = Field(default=20, ge=1, le=50)

    @model_validator(mode="after")
    def _center_must_be_complete(self) -> "VenueQueryRequest":
        if (self.lat is None) != (self.lng is None):
            raise ValueError("lat 和 lng 必须同时提供，或同时省略")

        if self.location_text is not None:
            self.location_text = self.location_text.strip() or None
        if self.location_text is not None and self.lat is not None:
            raise ValueError("location_text 与 lat/lng 只能二选一")

        self.categories = [
            item.strip() for item in self.categories if item.strip()
        ]
        return self


class VenueOut(BaseModel):
    """一个场地。map_url 已转成高德/腾讯通用的 GCJ-02 坐标。"""

    id: str
    name: str
    category: str
    address: str | None = None
    district: str | None = None
    tel: str | None = None
    lat: float
    lng: float
    distance_km: float
    is_free: bool | None = None
    tags: list[str] = Field(default_factory=list)
    map_url: str | None = None
    source_id: str


class VenueListResponse(BaseModel):
    count: int
    items: list[VenueOut]
    categories: list[str] = Field(default_factory=list)
    location_label: str | None = None
    center_lat: float | None = None
    center_lng: float | None = None


class VenueRefreshResponse(VenueListResponse):
    """刷新结果：抓了多少、新增多少、更新多少，再附上刷新后的附近列表。"""

    fetched: int = 0
    inserted: int = 0
    updated: int = 0
