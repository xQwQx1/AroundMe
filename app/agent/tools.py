"""Agent 的工具集。

一个工具包含三部分：
1. JSON Schema（给模型看）：说明怎么调、参数是什么；
2. Pydantic 参数模型（给程序看）：把模型给的参数再校验一遍；
3. handler（真正执行）。

工具出错不会让 Agent 崩掉：把 {"error": ...} 当作“观察结果”返回给模型，
让它自己决定要不要换参数重试。这比直接抛异常更接近真实对话。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from app.application.catalog import get_event, list_sources, list_tags
from app.application.errors import (
    GeocodingError,
    RouteError,
    VenueSearchError,
    WebSearchError,
)
from app.application.geocoding import Geocoder, geocode_text
from app.application.routing import plan_route
from app.application.search import search_events
from app.application.venue_service import ensure_venues, nearby_venues
from app.config import CityProfile
from app.domain.errors import DomainValidationError
from app.domain.geo import GeoPoint
from app.domain.models import Event, TimeWindow, UserQuery
from app.domain.ranking import EventScore
from app.infra.routing import TencentRouteClient


class SearchArgs(BaseModel):
    interests: list[str] = Field(default_factory=list, max_length=5)
    radius_km: float = Field(default=5.0, ge=0.5, le=50)
    budget_max_yuan: float | None = Field(default=None, ge=0)
    days: int | None = Field(default=None, ge=1, le=365)
    limit: int = Field(default=10, ge=1, le=20)


class DetailArgs(BaseModel):
    event_id: str = Field(min_length=1, max_length=100)


class ShortlistArgs(BaseModel):
    event_ids: list[str] = Field(min_length=1, max_length=20)


class LocationArgs(BaseModel):
    text: str = Field(min_length=1, max_length=120)


class VenueArgs(BaseModel):
    categories: list[str] = Field(default_factory=list, max_length=5)
    radius_km: float = Field(default=5.0, ge=0.5, le=30)
    limit: int = Field(default=8, ge=1, le=20)


class RouteArgs(BaseModel):
    destination: str = Field(min_length=1, max_length=120)
    origin: str | None = Field(default=None, max_length=120)
    mode: Literal["walking", "bicycling", "driving"] = "walking"


class WebSearchArgs(BaseModel):
    query: str = Field(min_length=2, max_length=120)
    max_results: int = Field(default=5, ge=1, le=8)


@dataclass
class ToolContext:
    """一次 Agent 运行的上下文：工具需要的东西都从这里拿。"""

    db_path: Path
    city: CityProfile
    now: datetime
    geocoder: Geocoder | None = None
    route_client: TencentRouteClient | None = None
    place_client: Any | None = None
    web_searcher: Any | None = None
    allow_web: bool = False
    # resolve_location 解析出的中心点；后续 search_events 优先用它。
    location: GeoPoint | None = None
    last_results: list[EventScore] = field(default_factory=list)
    last_venues: list = field(default_factory=list)
    shortlist: list[str] = field(default_factory=list)


TOOL_SPECS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "search_events",
            "description": "按兴趣、半径、预算、未来天数搜索活动，返回按相关度排序的列表。",
            "parameters": {
                "type": "object",
                "properties": {
                    "interests": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "兴趣标签，最好来自 list_tags 的返回值，最多 5 个",
                    },
                    "radius_km": {
                        "type": "number",
                        "description": "搜索半径（公里），0.5-50，默认 5",
                    },
                    "budget_max_yuan": {
                        "type": "number",
                        "description": "预算上限（元），不填表示不限",
                    },
                    "days": {
                        "type": "integer",
                        "description": "只看未来几天内，1-365，不填表示不限",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "返回几条，1-20，默认 8",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "resolve_location",
            "description": (
                "把用户说的地点（如“珠江新城”“天河体育中心”）解析成坐标。"
                "调用成功后，后续 search_events 会以这个地点为圆心搜索。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {
                        "type": "string",
                        "description": "地点名称或地址，尽量保留用户原话",
                    }
                },
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_event_detail",
            "description": "查一个活动的详情：完整地址、简介、来源链接、可信度理由。",
            "parameters": {
                "type": "object",
                "properties": {
                    "event_id": {"type": "string", "description": "活动 id，如 seed-001"},
                },
                "required": ["event_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_tags",
            "description": "列出当前数据库里有哪些兴趣标签，用于把用户的话映射成标签。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_sources",
            "description": "列出数据源及各自贡献的活动数，用于解释数据来自哪里。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "find_venues",
            "description": (
                "找附近的去处：公园、绿道、景点、美食、咖啡、商场、电影院、博物馆等。"
                "用户说“散步”“骑车”“吃点好的”“带孩子去哪”时用它。"
                "圆心默认用 resolve_location 的结果。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "categories": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": (
                            "类目，可为空表示全部；可用：美食、咖啡、公园、绿道、"
                            "景点、商场、市场、动物园、电影院、博物馆等"
                        ),
                    },
                    "radius_km": {
                        "type": "number",
                        "description": "搜索半径（公里），0.5-30，默认 5",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "返回几个，1-20，默认 8",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "plan_route",
            "description": (
                "规划从起点到终点的路线，返回距离、预计时间和主要路段。"
                "用户问“怎么走”“骑车要多久”“散步路线”时用。"
                "起点不填就用当前定位/城市中心。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "destination": {
                        "type": "string",
                        "description": "终点，地点名或地址",
                    },
                    "origin": {
                        "type": "string",
                        "description": "起点，不填用当前定位/城市中心",
                    },
                    "mode": {
                        "type": "string",
                        "enum": ["walking", "bicycling", "driving"],
                        "description": "出行方式：步行/骑行/驾车，默认步行",
                    },
                },
                "required": ["destination"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": (
                "联网搜索公开网页（Tavily）。本地库里没有的演出、活动、"
                "新开的店、临时市集，可以用它找线索。返回标题、链接和摘要，"
                "需要自己判断可信度并在回答里标明来源。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "搜索词，建议带城市和时间，如“广州 番禺 2026年11月 亲子活动”",
                    },
                    "max_results": {
                        "type": "integer",
                        "description": "返回几条，1-8，默认 5",
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "save_shortlist",
            "description": "把候选活动记入本次短名单，最后一起返回给用户。",
            "parameters": {
                "type": "object",
                "properties": {
                    "event_ids": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "要保存的活动 id",
                    }
                },
                "required": ["event_ids"],
            },
        },
    },
]


def execute_tool(
    name: str, arguments: dict[str, Any], context: ToolContext
) -> dict[str, Any]:
    """执行一个工具，永远返回可 JSON 序列化的字典。"""
    handler = _HANDLERS.get(name)
    if handler is None:
        return {"error": f"未知工具：{name}"}

    try:
        return handler(arguments, context)
    except ValidationError as exc:
        return {"error": f"参数不合法：{_first_error(exc)}"}
    except DomainValidationError as exc:
        return {"error": f"{exc.field}: {exc.message}"}
    except GeocodingError as exc:
        # 地点解析失败也是一种“观察结果”，让模型自己决定换个说法或换城市中心。
        return {
            "error": str(exc),
            "hint": (
                "地点解析失败时不要结束回答：省略地点，直接调用 search_events "
                "按城市中心搜索，并在回答里说明地点没能识别。"
            ),
        }
    except VenueSearchError as exc:
        return {"error": str(exc)}
    except RouteError as exc:
        return {"error": str(exc)}
    except WebSearchError as exc:
        return {"error": str(exc)}


def _search(arguments: dict[str, Any], context: ToolContext) -> dict[str, Any]:
    args = SearchArgs.model_validate(arguments)

    center = context.location or GeoPoint(
        context.city.center_lat, context.city.center_lng
    )
    query = UserQuery(
        center=center,
        city=context.city.name,
        radius_km=args.radius_km,
        interests=tuple(dict.fromkeys(args.interests)),
        budget_max_cents=(
            None
            if args.budget_max_yuan is None
            else int(round(args.budget_max_yuan * 100))
        ),
        time_window=(
            TimeWindow(
                start=context.now,
                end=context.now + timedelta(days=args.days),
            )
            if args.days is not None
            else None
        ),
        limit=args.limit,
    )

    result = search_events(context.db_path, query)
    context.last_results = list(result.items)

    return {
        "count": len(result.items),
        "center": {"lat": round(center.lat, 6), "lng": round(center.lng, 6)},
        "stats": {
            "candidates": result.stats.candidates,
            "excluded_distance": result.stats.excluded_distance,
            "excluded_price": result.stats.excluded_price,
            "excluded_time": result.stats.excluded_time,
        },
        "events": [_event_brief(item) for item in result.items],
    }


def _resolve_location(
    arguments: dict[str, Any], context: ToolContext
) -> dict[str, Any]:
    args = LocationArgs.model_validate(arguments)
    result = geocode_text(
        context.db_path,
        context.city,
        args.text,
        geocoder=context.geocoder,
        now=context.now,
    )
    context.location = result.point

    return {
        "lat": round(result.point.lat, 6),
        "lng": round(result.point.lng, 6),
        "formatted_address": result.formatted_address,
        "district": result.district,
        "source": result.source,
    }



def _venues(arguments: dict[str, Any], context: ToolContext) -> dict[str, Any]:
    args = VenueArgs.model_validate(arguments)
    center = context.location or GeoPoint(
        context.city.center_lat, context.city.center_lng
    )
    hits = nearby_venues(
        context.db_path,
        center=center,
        radius_km=args.radius_km,
        categories=tuple(dict.fromkeys(args.categories)),
        limit=args.limit,
        city=context.city.name,
    )
    if not hits and context.place_client is not None:
        hits = ensure_venues(
            context.db_path,
            center=center,
            radius_km=args.radius_km,
            categories=tuple(dict.fromkeys(args.categories)),
            city=context.city.name,
            client=context.place_client,
        )[: args.limit]

    # “绿道”在腾讯库里覆盖很少：没有就退一步找公园，别直接说“没有”。
    if not hits and "绿道" in args.categories:
        hits = ensure_venues(
            context.db_path,
            center=center,
            radius_km=args.radius_km,
            categories=("公园",),
            city=context.city.name,
            client=context.place_client,
        )[: args.limit]

    context.last_venues = list(hits)

    return {
        "count": len(hits),
        "center": {"lat": round(center.lat, 6), "lng": round(center.lng, 6)},
        "venues": [
            {
                "name": hit.venue.name,
                "category": hit.venue.category,
                "distance_km": round(hit.distance_km, 2),
                "address": hit.venue.address,
                "district": hit.venue.district,
                "tel": hit.venue.tel,
                "is_free": hit.venue.is_free,
            }
            for hit in hits
        ],
    }


def _route(arguments: dict[str, Any], context: ToolContext) -> dict[str, Any]:
    args = RouteArgs.model_validate(arguments)
    origin_point = context.location or GeoPoint(
        context.city.center_lat, context.city.center_lng
    )

    plan = plan_route(
        context.db_path,
        context.city,
        client=context.route_client,
        origin=None if args.origin else origin_point,
        origin_text=args.origin,
        destination_text=args.destination,
        mode=args.mode,
        geocoder=context.geocoder,
    )

    return {
        "mode": plan.mode,
        "distance_km": plan.distance_km,
        "duration_min": plan.duration_min,
        "origin": plan.origin_label,
        "destination": plan.destination_label,
        "steps": [
            {"instruction": step.instruction, "distance_m": step.distance_m}
            for step in plan.steps[:6]
        ],
    }


def _web_search(
    arguments: dict[str, Any], context: ToolContext
) -> dict[str, Any]:
    args = WebSearchArgs.model_validate(arguments)

    if not context.allow_web:
        return {
            "error": "联网搜索未开启。",
            "hint": "请让用户在界面上打开“允许联网搜索”，或先用本地数据回答。",
        }
    if context.web_searcher is None:
        return {"error": "没有配置 Tavily key，联网搜索不可用。"}

    results = context.web_searcher.search(
        args.query, max_results=args.max_results
    )
    return {
        "count": len(results),
        "results": [
            {
                "title": item.title,
                "url": item.url,
                "content": item.content[:300],
            }
            for item in results
        ],
    }


def _detail(arguments: dict[str, Any], context: ToolContext) -> dict[str, Any]:
    args = DetailArgs.model_validate(arguments)
    event = get_event(context.db_path, args.event_id)
    if event is None:
        return {"error": f"没有这个活动：{args.event_id}"}

    return {
        "id": event.id,
        "title": event.title,
        "summary": event.summary,
        "start_at": event.start_at.isoformat(),
        "end_at": event.end_at.isoformat() if event.end_at else None,
        "venue_name": event.venue_name,
        "address": event.address,
        "district": event.district,
        "price": _format_price(event),
        "tags": list(event.tags),
        "trust": _trust_brief(event),
        "sources": [
            {"source_id": source.source_id, "url": source.source_url}
            for source in event.sources
        ],
    }


def _tags(_arguments: dict[str, Any], context: ToolContext) -> dict[str, Any]:
    summaries = list_tags(context.db_path)
    return {
        "count": len(summaries),
        "tags": [summary.tag for summary in summaries],
    }


def _sources(_arguments: dict[str, Any], context: ToolContext) -> dict[str, Any]:
    summaries = list_sources(context.db_path)
    return {
        "count": len(summaries),
        "sources": [
            {
                "id": summary.id,
                "name": summary.name,
                "kind": summary.kind.value,
                "event_count": summary.event_count,
            }
            for summary in summaries
        ],
    }


def _shortlist(arguments: dict[str, Any], context: ToolContext) -> dict[str, Any]:
    args = ShortlistArgs.model_validate(arguments)
    added: list[str] = []
    for event_id in args.event_ids:
        if event_id not in context.shortlist:
            context.shortlist.append(event_id)
            added.append(event_id)
    return {"added": added, "total": len(context.shortlist)}


def _event_brief(score: EventScore) -> dict[str, Any]:
    event = score.event
    return {
        "id": event.id,
        "title": event.title,
        "start_at": event.start_at.isoformat(),
        "distance_km": round(score.distance_km, 2),
        "price": _format_price(event),
        "venue_name": event.venue_name,
        "district": event.district,
        "tags": list(event.tags),
        "matched_tags": list(score.matched_tags),
        "trust": _trust_brief(event),
    }


def _trust_brief(event: Event) -> dict[str, Any] | None:
    if event.trust is None:
        return None
    return {"score": event.trust.score, "level": event.trust.level.value}


def _format_price(event: Event) -> str:
    if event.is_free:
        return "免费"

    low = event.price_min_cents / 100
    if event.price_min_cents == 0 and event.price_max_cents in (None, 0):
        return "价格未知"
    if event.price_max_cents is None:
        return f"¥{low:g} 起"
    if event.price_max_cents == event.price_min_cents:
        return f"¥{low:g}"
    return f"¥{low:g}-{event.price_max_cents / 100:g}"


def _first_error(exc: ValidationError) -> str:
    errors = exc.errors()
    return errors[0]["msg"] if errors else "未知错误"


_HANDLERS: dict[str, Callable[[dict[str, Any], ToolContext], dict[str, Any]]] = {
    "search_events": _search,
    "resolve_location": _resolve_location,
    "find_venues": _venues,
    "plan_route": _route,
    "web_search": _web_search,
    "get_event_detail": _detail,
    "list_tags": _tags,
    "list_sources": _sources,
    "save_shortlist": _shortlist,
}
