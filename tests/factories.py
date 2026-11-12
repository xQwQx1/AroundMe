"""测试数据工厂。

测试只写自己关心的字段，其余用合理默认值，避免每个测试都堆一长串参数。
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.domain.enums import BudgetLevel, EventStatus, SourceKind
from app.domain.geo import GeoPoint
from app.domain.models import (
    Event,
    EventSource,
    RawRecord,
    UserProfile,
    UserQuery,
    compute_content_hash,
)
from app.domain.trust import SourceInfo


def make_source(**overrides) -> EventSource:
    values = {
        "source_id": "seed",
        "external_id": "seed-001",
        "source_url": "https://example.com/events/1",
        "match_confidence": 1.0,
    }
    values.update(overrides)
    return EventSource(**values)


def make_event(**overrides) -> Event:
    values = {
        "title": "广州爵士夜",
        "start_at": datetime(2026, 11, 15, 20, 0, tzinfo=timezone.utc),
        "end_at": datetime(2026, 11, 15, 22, 0, tzinfo=timezone.utc),
        "city": "广州",
        "district": "天河区",
        "venue_name": "广州大剧院",
        "geo": GeoPoint(23.1291, 113.2644),
        "price_min_cents": 0,
        "price_max_cents": 0,
        "is_free": True,
        "tags": ("爵士", "演出"),
        "sources": (make_source(),),
        "status": EventStatus.ACTIVE,
    }
    values.update(overrides)
    return Event(**values)


def make_query(**overrides) -> UserQuery:
    values = {
        "center": GeoPoint(23.1291, 113.2644),
        "city": "广州",
        "radius_km": 5.0,
        "interests": ("爵士", "展览"),
        "budget_max_cents": 20000,
    }
    values.update(overrides)
    return UserQuery(**values)


def make_profile(**overrides) -> UserProfile:
    values = {
        "id": "user-001",
        "home": GeoPoint(23.1291, 113.2644),
        "interests": (("爵士", 0.8), ("展览", 0.5)),
        "budget_level": BudgetLevel.MEDIUM,
        "default_radius_km": 5.0,
    }
    values.update(overrides)
    return UserProfile(**values)


def make_raw_record(**overrides) -> RawRecord:
    payload = {"title": "测试活动", "start": "2026-11-15T20:00:00+08:00"}
    values = {
        "source_id": "seed",
        "fetched_at": datetime(2026, 11, 1, 12, 0, tzinfo=timezone.utc),
        "payload": payload,
        "content_hash": compute_content_hash(payload),
    }
    values.update(overrides)
    return RawRecord(**values)


def make_source_info(**overrides) -> SourceInfo:
    values = {
        "source_id": "seed-gz",
        "kind": SourceKind.SEED,
        "reliability_prior": 0.8,
    }
    values.update(overrides)
    return SourceInfo(**values)
