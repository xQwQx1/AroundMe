"""联网线索接口：Tavily 搜索 + LLM 抽取。

返回的是“未核实线索”，不会写 event 表；确认后由客户端调用 POST /events。
"""

from __future__ import annotations

from app.api.schemas import (
    WebLeadOut,
    WebResearchRequest,
    WebResearchResponse,
)
from app.application.web_research import web_research
from app.config import Settings
from app.infra.websearch import web_search_from_settings
from app.llm.settings import chat_config_from_settings


def run_web_research(
    settings: Settings, request: WebResearchRequest
) -> WebResearchResponse:
    result = web_research(
        request.question,
        city_name=settings.city.name,
        searcher=web_search_from_settings(settings),
        llm_config=chat_config_from_settings(settings),
        max_results=request.max_results,
        daily_limit=settings.web_search_daily_limit,
    )

    leads = [
        WebLeadOut(
            title=lead.title,
            start_at=lead.start_at,
            end_at=lead.end_at,
            venue_name=lead.venue_name,
            address=lead.address,
            price_text=lead.price_text,
            summary=lead.summary,
            booking_url=lead.booking_url,
            source_title=lead.source_title,
            source_url=lead.source_url,
            confidence=lead.confidence,
        )
        for lead in result.leads
    ]

    return WebResearchResponse(
        mode="tavily",
        count=len(leads),
        leads=leads,
        queries=list(result.queries),
        warnings=list(result.warnings),
        results_count=result.results_count,
    )
