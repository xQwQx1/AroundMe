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
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from app.application.catalog import get_event, list_sources, list_tags
from app.application.search import search_events
from app.config import CityProfile
from app.domain.errors import DomainValidationError
from app.domain.geo import GeoPoint
from app.domain.models import Event, TimeWindow, UserQuery
from app.domain.ranking import EventScore


class SearchArgs(BaseModel):
    interests: list[str] = Field(default_factory=list, max_length=5)
    radius_km: float = Field(default=5.0, ge=0.5, le=50)
    budget_max_yuan: float | None = Field(default=None, ge=0)
    days: int | None = Field(default=None, ge=1, le=365)
    limit: int = Field(default=5, ge=1, le=20)


class DetailArgs(BaseModel):
    event_id: str = Field(min_length=1, max_length=100)


class ShortlistArgs(BaseModel):
    event_ids: list[str] = Field(min_length=1, max_length=20)


@dataclass
class ToolContext:
    """一次 Agent 运行的上下文：工具需要的东西都从这里拿。"""

    db_path: Path
    city: CityProfile
    now: datetime
    last_results: list[EventScore] = field(default_factory=list)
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
                        "description": "返回几条，1-20，默认 5",
                    },
                },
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


def _search(arguments: dict[str, Any], context: ToolContext) -> dict[str, Any]:
    args = SearchArgs.model_validate(arguments)

    query = UserQuery(
        center=GeoPoint(context.city.center_lat, context.city.center_lng),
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
        "stats": {
            "candidates": result.stats.candidates,
            "excluded_distance": result.stats.excluded_distance,
            "excluded_price": result.stats.excluded_price,
            "excluded_time": result.stats.excluded_time,
        },
        "events": [_event_brief(item) for item in result.items],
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
    "get_event_detail": _detail,
    "list_tags": _tags,
    "list_sources": _sources,
    "save_shortlist": _shortlist,
}
