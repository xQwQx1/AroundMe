"""API 路由。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from app.api.agent import run_agent_request
from app.api.health import check_health
from app.api.parse import extract_text, parse_text
from app.api.profile import load_profile, submit_feedback
from app.api.schemas import (
    AgentRequest,
    AgentResponse,
    EventDetail,
    ExtractRequest,
    ExtractResponse,
    FeedbackRequest,
    FeedbackResponse,
    HealthResponse,
    ParseRequest,
    ParseResponse,
    ProfileOut,
    SearchRequest,
    SearchResponse,
    SourceListResponse,
    TagListResponse,
)
from app.api.search import load_event_detail, load_sources, load_tags, run_search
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


@router.get("/events/{event_id}", response_model=EventDetail, tags=["events"])
def event_detail(
    event_id: str,
    settings: Settings = Depends(get_settings),
) -> EventDetail:
    detail = load_event_detail(settings, event_id)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"活动不存在：{event_id}")
    return detail


@router.get("/sources", response_model=SourceListResponse, tags=["system"])
def sources(settings: Settings = Depends(get_settings)) -> SourceListResponse:
    return load_sources(settings)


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
