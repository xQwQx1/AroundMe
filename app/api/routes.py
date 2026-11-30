"""API 路由。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import HTMLResponse, StreamingResponse

from app.api.agent import run_agent_request
from app.api.chat import load_chat_history, run_chat, run_chat_stream
from app.api.geocode import run_geocode
from app.api.health import check_health
from app.api.locate import build_locate_page, safe_return_url
from app.api.manual import save_event
from app.api.parse import extract_text, parse_text
from app.api.profile import load_profile, submit_feedback
from app.api.research import run_research
from app.api.route import run_route
from app.api.schemas import (
    AgentRequest,
    AgentResponse,
    ChatHistoryResponse,
    ChatRequest,
    ChatResponse,
    EventDetail,
    ExtractRequest,
    ExtractResponse,
    FeedbackRequest,
    FeedbackResponse,
    GeocodeRequest,
    GeocodeResponse,
    HealthResponse,
    ManualEventRequest,
    ManualEventResponse,
    ParseRequest,
    ParseResponse,
    ProfileOut,
    ResearchRequest,
    ResearchResponse,
    RouteRequest,
    RouteResponse,
    SearchRequest,
    SearchResponse,
    SourceListResponse,
    TagListResponse,
    VenueListResponse,
    VenueQueryRequest,
    VenueRefreshResponse,
    WebResearchRequest,
    WebResearchResponse,
)
from app.api.search import load_event_detail, load_sources, load_tags, run_search
from app.api.venues import list_venues, refresh_venue_list
from app.api.web_research import run_web_research
from app.config import Settings, get_settings

router = APIRouter()


@router.get("/health", response_model=HealthResponse, tags=["system"])
def health(settings: Settings = Depends(get_settings)) -> HealthResponse:
    return check_health(settings)


@router.post("/search", response_model=SearchResponse, tags=["search"])
def search(
    request: SearchRequest,
    settings: Settings = Depends(get_settings),
) -> SearchResponse:
    return run_search(settings, request)


@router.post("/geocode", response_model=GeocodeResponse, tags=["search"])
def geocode(
    request: GeocodeRequest,
    settings: Settings = Depends(get_settings),
) -> GeocodeResponse:
    return run_geocode(settings, request)


@router.get("/events/{event_id}", response_model=EventDetail, tags=["events"])
def event_detail(
    event_id: str,
    settings: Settings = Depends(get_settings),
) -> EventDetail:
    detail = load_event_detail(settings, event_id)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"活动不存在：{event_id}")
    return detail


@router.post("/events", response_model=ManualEventResponse, tags=["events"])
def create_event(
    request: ManualEventRequest,
    settings: Settings = Depends(get_settings),
) -> ManualEventResponse:
    """手动入库：粘贴/抽取结果确认后写库，走与抓取相同的去重与可信度链路。"""
    return save_event(settings, request)


@router.get("/sources", response_model=SourceListResponse, tags=["system"])
def sources(settings: Settings = Depends(get_settings)) -> SourceListResponse:
    return load_sources(settings)


@router.post("/venues/search", response_model=VenueListResponse, tags=["venues"])
def search_venues(
    request: VenueQueryRequest,
    settings: Settings = Depends(get_settings),
) -> VenueListResponse:
    """找附近的公园、动物园、电影院等场地。"""
    return list_venues(settings, request)


@router.post("/venues/refresh", response_model=VenueRefreshResponse, tags=["venues"])
def refresh_venues(
    request: VenueQueryRequest,
    settings: Settings = Depends(get_settings),
) -> VenueRefreshResponse:
    """按当前位置从地图拉一批场地入库，再返回刷新后的列表。"""
    return refresh_venue_list(settings, request)


@router.get("/tags", response_model=TagListResponse, tags=["system"])
def tags(settings: Settings = Depends(get_settings)) -> TagListResponse:
    return load_tags(settings)


@router.post("/parse", response_model=ParseResponse, tags=["llm"])
def parse(
    request: ParseRequest,
    settings: Settings = Depends(get_settings),
) -> ParseResponse:
    return parse_text(settings, request)


@router.post("/extract", response_model=ExtractResponse, tags=["llm"])
def extract(
    request: ExtractRequest,
    settings: Settings = Depends(get_settings),
) -> ExtractResponse:
    return extract_text(settings, request)


@router.post("/agent", response_model=AgentResponse, tags=["agent"])
def agent(
    request: AgentRequest,
    settings: Settings = Depends(get_settings),
) -> AgentResponse:
    return run_agent_request(settings, request)


@router.post("/chat", response_model=ChatResponse, tags=["agent"])
def chat(
    request: ChatRequest,
    settings: Settings = Depends(get_settings),
) -> ChatResponse:
    """多轮对话：带 session_id 继续上一轮，历史消息会一起给模型。"""
    return run_chat(settings, request)


@router.post("/chat/stream", tags=["agent"])
def chat_stream(
    request: ChatRequest,
    settings: Settings = Depends(get_settings),
) -> StreamingResponse:
    """流式对话（SSE）：plan / tool / replan / delta 事件，最后一条是 done。"""
    return StreamingResponse(
        run_chat_stream(settings, request),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get(
    "/chat/{session_id}", response_model=ChatHistoryResponse, tags=["agent"]
)
def chat_history(
    session_id: str,
    settings: Settings = Depends(get_settings),
) -> ChatHistoryResponse:
    """取回一个会话的文本历史。刷新页面或重新定位后用它恢复对话。"""
    return load_chat_history(settings, session_id)


@router.get("/locate", response_class=HTMLResponse, include_in_schema=False)
def locate(
    return_url: str | None = Query(default=None, alias="return"),
    settings: Settings = Depends(get_settings),
) -> HTMLResponse:
    """浏览器定位页：拿坐标后整页跳回 `return_url`（带 ?lat=&lng=&acc=）。

    单独做一页是因为 Streamlit 组件在 iframe 里改不了父页面地址。
    """
    return HTMLResponse(build_locate_page(safe_return_url(return_url, settings.ui_url)))



@router.post("/research", response_model=ResearchResponse, tags=["agent"])
def research(
    request: ResearchRequest,
    settings: Settings = Depends(get_settings),
) -> ResearchResponse:
    """研究模式：LLM 扩词召回 + 逐条评判。没有 LLM 时退化为普通搜索。"""
    return run_research(settings, request)


@router.post(
    "/research/web", response_model=WebResearchResponse, tags=["agent"]
)
def research_web(
    request: WebResearchRequest,
    settings: Settings = Depends(get_settings),
) -> WebResearchResponse:
    """联网线索：Tavily 搜索 + LLM 抽取，返回未核实线索（不入库）。"""
    return run_web_research(settings, request)


@router.post("/route", response_model=RouteResponse, tags=["agent"])
def route(
    request: RouteRequest,
    settings: Settings = Depends(get_settings),
) -> RouteResponse:
    """路线规划：步行 / 骑行 / 驾车。"""
    return run_route(settings, request)


@router.get("/profile/{profile_id}", response_model=ProfileOut, tags=["profile"])
def profile(
    profile_id: str,
    settings: Settings = Depends(get_settings),
) -> ProfileOut:
    return load_profile(settings, profile_id)


@router.post("/feedback", response_model=FeedbackResponse, tags=["profile"])
def feedback(
    request: FeedbackRequest,
    settings: Settings = Depends(get_settings),
) -> FeedbackResponse:
    return submit_feedback(settings, request)
