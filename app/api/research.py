"""研究模式接口：扩词召回 + 评判。

编排和 /search 类似，区别只在于把 query 交给 research_events，
并在结果里带上 relevance / verdict / judge_reason。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.api.schemas import (
    ResearchItemOut,
    ResearchRequest,
    ResearchResponse,
)
from app.api.search import BUDGET_BY_LEVEL, to_search_item
from app.application.catalog import list_tags
from app.application.geocoding import Geocoder, geocode_text
from app.application.profile_service import load_profile_context
from app.application.research import research_events
from app.config import Settings
from app.domain.geo import GeoPoint
from app.domain.models import TimeWindow, UserQuery
from app.infra.geocoding import geocoder_from_settings
from app.llm.settings import chat_config_from_settings


def run_research(
    settings: Settings,
    request: ResearchRequest,
    *,
    geocoder: Geocoder | None = None,
) -> ResearchResponse:
    city = settings.city
    now = datetime.now(timezone.utc)

    context = None
    if request.profile_id:
        context = load_profile_context(settings.database_path, request.profile_id)
    profile = context.profile if context else None

    location_label: str | None = None
    if request.location_text:
        provider = (
            geocoder if geocoder is not None else geocoder_from_settings(settings)
        )
        located = geocode_text(
            settings.database_path,
            city,
            request.location_text,
            geocoder=provider,
            now=now,
        )
        center = located.point
        location_label = located.formatted_address or located.query
    elif request.lat is not None and request.lng is not None:
        center = GeoPoint(request.lat, request.lng)
    elif profile is not None and profile.home is not None:
        center = profile.home
    else:
        center = GeoPoint(city.center_lat, city.center_lng)

    radius_km = request.radius_km
    if radius_km is None:
        radius_km = (
            profile.default_radius_km if profile else city.default_radius_km
        )

    budget_cents = _yuan_to_cents(request.budget_max_yuan)
    if budget_cents is None and profile is not None:
        budget_cents = BUDGET_BY_LEVEL.get(profile.budget_level.value)

    query = UserQuery(
        center=center,
        city=city.name,
        radius_km=radius_km,
        interests=(),
        budget_max_cents=budget_cents,
        time_window=(
            TimeWindow(start=now, end=now + timedelta(days=request.days))
            if request.days is not None
            else None
        ),
        limit=request.limit,
    )

    tags = [summary.tag for summary in list_tags(settings.database_path)]
    config = chat_config_from_settings(settings)

    result = research_events(
        settings.database_path,
        request.question,
        query,
        llm_config=config,
        tags=tags,
        profile=profile,
        now=now,
    )

    items = []
    for item in result.items:
        base = to_search_item(item.score).model_dump()
        items.append(
            ResearchItemOut(
                **base,
                relevance=item.relevance,
                verdict=item.verdict,
                judge_reason=item.reason,
            )
        )

    return ResearchResponse(
        mode="llm" if config is not None else "rules",
        count=len(items),
        items=items,
        expanded_terms=list(result.expanded_terms),
        warnings=list(result.warnings),
        judged=result.judged,
        location_label=location_label,
        center_lat=center.lat,
        center_lng=center.lng,
    )


def _yuan_to_cents(value: float | None) -> int | None:
    if value is None:
        return None
    return int(round(value * 100))
