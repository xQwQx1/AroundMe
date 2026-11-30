from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.agent.tools import ToolContext, execute_tool
from app.application.geocoding import GeocodeHit
from app.application.ingest import ingest_seed
from app.config import GUANGZHOU
from app.domain.geo import GeoPoint
from app.infra.db.migrate import migrate

NOW = datetime(2026, 11, 12, 6, 0, tzinfo=timezone.utc)
GUANGZHOU_BBOX = (22.55, 112.95, 23.95, 114.05)


class FakeGeocoder:
    provider = "fake"

    def __init__(self, point: GeoPoint) -> None:
        self.point = point
        self.calls: list[str] = []

    def geocode(self, text: str, *, city: str | None = None) -> GeocodeHit:
        self.calls.append(text)
        return GeocodeHit(
            point=self.point,
            formatted_address="珠江新城",
            district="天河区",
        )


@pytest.fixture
def context(tmp_path: Path) -> ToolContext:
    db_path = tmp_path / "tools.db"
    migrate(db_path)
    ingest_seed(db_path, now=NOW, city_bbox=GUANGZHOU_BBOX)
    return ToolContext(db_path=db_path, city=GUANGZHOU, now=NOW)


def test_search_tool_returns_events(context: ToolContext) -> None:
    result = execute_tool(
        "search_events", {"radius_km": 20, "limit": 3}, context
    )

    assert "error" not in result
    assert result["count"] == 3
    assert len(result["events"]) == 3
    assert len(context.last_results) == 3

    first = result["events"][0]
    assert first["id"]
    assert "trust" in first


def test_search_tool_rejects_invalid_arguments(context: ToolContext) -> None:
    result = execute_tool("search_events", {"radius_km": 0}, context)

    assert "error" in result
    assert "参数不合法" in result["error"]
    assert context.last_results == []


def test_search_tool_accepts_budget_and_days(context: ToolContext) -> None:
    result = execute_tool(
        "search_events",
        {"radius_km": 50, "budget_max_yuan": 50, "days": 365, "limit": 20},
        context,
    )

    assert "error" not in result
    for event in result["events"]:
        assert event["price"] == "免费" or "¥" in event["price"]


def test_detail_tool_returns_event(context: ToolContext) -> None:
    result = execute_tool("get_event_detail", {"event_id": "seed-001"}, context)

    assert result["title"] == "广州爵士周末：三重奏现场"
    assert result["sources"][0]["source_id"] == "seed-gz"
    assert result["trust"]["level"] in {"A", "B", "C", "D"}


def test_detail_tool_reports_unknown_id(context: ToolContext) -> None:
    result = execute_tool("get_event_detail", {"event_id": "nope"}, context)

    assert "error" in result


def test_tags_tool_lists_tags(context: ToolContext) -> None:
    result = execute_tool("list_tags", {}, context)

    assert result["count"] > 10
    assert "爵士" in result["tags"]


def test_sources_tool_lists_seed_source(context: ToolContext) -> None:
    result = execute_tool("list_sources", {}, context)

    assert result["count"] == 1
    assert result["sources"][0]["id"] == "seed-gz"


def test_shortlist_tool_deduplicates(context: ToolContext) -> None:
    first = execute_tool("save_shortlist", {"event_ids": ["seed-001"]}, context)
    second = execute_tool(
        "save_shortlist", {"event_ids": ["seed-001", "seed-002"]}, context
    )

    assert first["total"] == 1
    assert second["added"] == ["seed-002"]
    assert context.shortlist == ["seed-001", "seed-002"]


def test_unknown_tool_returns_error(context: ToolContext) -> None:
    result = execute_tool("delete_everything", {}, context)

    assert "error" in result


def test_resolve_location_sets_search_center(context: ToolContext) -> None:
    context.geocoder = FakeGeocoder(GeoPoint(23.1065, 113.3245))

    located = execute_tool("resolve_location", {"text": "珠江新城"}, context)

    assert "error" not in located
    assert located["district"] == "天河区"
    assert located["source"] == "cache" or located["source"] == "provider"
    assert context.location == GeoPoint(23.1065, 113.3245)

    searched = execute_tool("search_events", {"radius_km": 2}, context)
    assert searched["center"]["lat"] == pytest.approx(23.1065, abs=1e-6)
    assert searched["center"]["lng"] == pytest.approx(113.3245, abs=1e-6)


def test_resolve_location_without_geocoder_returns_error(
    context: ToolContext,
) -> None:
    result = execute_tool("resolve_location", {"text": "珠江新城"}, context)

    assert "error" in result
    assert "TENCENT" in result["error"]
    assert "search_events" in result["hint"]
    assert context.location is None


def test_resolve_location_rejects_blank_text(context: ToolContext) -> None:
    result = execute_tool("resolve_location", {"text": ""}, context)

    assert "参数不合法" in result["error"]
