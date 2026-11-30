"""API 侧编排：HTTP 请求 → 领域查询 → 响应模型。

这一层不做业务判断，只做三件事：
1. 把请求里的“元”换算成内部的“分”，把“天数”换算成时间窗；
2. 调用应用层；
3. 把领域对象摊平成 JSON 友好的结构。
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timedelta, timezone

from app.api.schemas import (
    EventDetail,
    SearchItem,
    SearchRequest,
    SearchResponse,
    SearchStats,
    SourceListResponse,
    SourceOut,
    SourceRef,
    TagListResponse,
    TagOut,
    TrustOut,
)
from app.application.catalog import get_event, list_sources, list_tags
from app.application.geocoding import Geocoder, geocode_text
from app.application.profile_service import load_profile_context
from app.application.search import search_events
from app.application.source_health import load_health
from app.config import Settings
from app.domain.geo import GeoPoint
from app.domain.models import Event, TimeWindow, UserQuery
from app.domain.ranking import EventScore
from app.infra.geocoding import geocoder_from_settings


BUDGET_BY_LEVEL = {
    "free": 0,
    "low": 5_000,
    "medium": 20_000,
    "high": 50_000,
}


def run_search(
    settings: Settings,
    request: SearchRequest,
    *,
    geocoder: Geocoder | None = None,
) -> SearchResponse:
    city = settings.city
    now = datetime.now(timezone.utc)

    context = None
    if request.profile_id:
        context = load_profile_context(
            settings.database_path, request.profile_id
        )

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
        # 重复的兴趣只保留一个，顺序不变。
        interests=tuple(dict.fromkeys(request.interests)),
        budget_max_cents=budget_cents,
        time_window=(
            TimeWindow(start=now, end=now + timedelta(days=request.days))
            if request.days is not None
            else None
        ),
        limit=request.limit,
    )

    result = search_events(
        settings.database_path,
        query,
        profile,
        seen_actions=context.seen_actions if context else None,
        popularity=context.popularity if context else None,
        diversify_results=profile is not None,
        sort_mode=request.sort,
        now=now,
    )

    return SearchResponse(
        city=city.name,
        count=len(result.items),
        items=[to_search_item(score) for score in result.items],
        stats=SearchStats(**asdict(result.stats)),
        location_label=location_label,
        center_lat=center.lat,
        center_lng=center.lng,
        sort=request.sort,
    )


def load_event_detail(settings: Settings, event_id: str) -> EventDetail | None:
    event = get_event(settings.database_path, event_id)
    if event is None:
        return None

    return EventDetail(
        **_base_fields(event),
        timezone=event.timezone,
        city=event.city,
        booking_url=event.booking_url,
        organizer=event.organizer,
        image_url=event.image_url,
        status=event.status.value,
        trust=_to_trust(event),
        sources=_to_sources(event),
    )


def load_sources(settings: Settings) -> SourceListResponse:
    summaries = list_sources(settings.database_path)
    health = load_health(settings.database_path)

    items = []
    for summary in summaries:
        state = health.get(summary.id)
        failures = state.consecutive_failures if state else 0
        if state is not None and state.is_open:
            status = "open"
        elif failures:
            status = "degraded"
        else:
            status = "ok"

        items.append(
            SourceOut(
                id=summary.id,
                name=summary.name,
                kind=summary.kind.value,
                reliability_prior=summary.reliability_prior,
                enabled=summary.enabled,
                event_count=summary.event_count,
                last_ok_at=state.last_ok_at if state else None,
                consecutive_failures=failures,
                status=status,
            )
        )
    return SourceListResponse(count=len(items), items=items)


def load_tags(settings: Settings) -> TagListResponse:
    summaries = list_tags(settings.database_path)
    items = [
        TagOut(tag=summary.tag, event_count=summary.event_count)
        for summary in summaries
    ]
    return TagListResponse(count=len(items), items=items)


def to_search_item(score: EventScore) -> SearchItem:
    return SearchItem(
        **_base_fields(score.event),
        trust=_to_trust(score.event),
        # 保留三位小数就够了，避免浮点噪声出现在 JSON 里。
        distance_km=round(score.distance_km, 3),
        score=round(score.total, 4),
        matched_tags=list(score.matched_tags),
        sources=_to_sources(score.event),
        reasons=list(score.reasons),
        # 分量只用于解释，同样做四舍五入。
        components={
            name: round(value, 4) for name, value in score.components.items()
        },
    )


def _base_fields(event: Event) -> dict[str, object]:
    """SearchItem 和 EventDetail 共用的字段，避免两处各写一遍。"""
    return {
        "id": event.id or "",
        "title": event.title,
        "summary": event.summary,
        "category": event.category,
        "start_at": event.start_at,
        "end_at": event.end_at,
        "venue_name": event.venue_name,
        "address": event.address,
        "district": event.district,
        "lat": event.geo.lat if event.geo else None,
        "lng": event.geo.lng if event.geo else None,
        "price_min_cents": event.price_min_cents,
        "price_max_cents": event.price_max_cents,
        "currency": event.currency,
        "is_free": event.is_free,
        "tags": list(event.tags),
    }


def _to_trust(event: Event) -> TrustOut | None:
    if event.trust is None:
        return None
    return TrustOut(
        score=event.trust.score,
        level=event.trust.level.value,
        reasons=list(event.trust.reasons),
    )


def _to_sources(event: Event) -> list[SourceRef]:
    return [
        SourceRef(
            source_id=source.source_id,
            external_id=source.external_id,
            source_url=source.source_url,
        )
        for source in event.sources
    ]


def _yuan_to_cents(value: float | None) -> int | None:
    if value is None:
        return None
    # 先四舍五入再取整，避免 19.99 * 100 = 1998.9999 这类浮点误差。
    return int(round(value * 100))
