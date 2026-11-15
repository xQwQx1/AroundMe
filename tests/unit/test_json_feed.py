from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

from app.sources.json_feed import JsonFeedSource

NOW = datetime(2026, 11, 12, 6, 0, tzinfo=timezone.utc)

ITEM = {
    "id": "json-001",
    "title": "测试活动",
    "start_at": "2026-11-20T20:00:00+08:00",
    "end_at": "2026-11-20T22:00:00+08:00",
    "city": "广州",
    "venue_name": "测试场馆",
    "district": "天河区",
    "lat": 23.117,
    "lng": 113.321,
    "price_min_yuan": 80,
    "price_max_yuan": 120,
    "is_free": False,
    "tags": ["爵士", "演出", "爵士"],
    "source_url": "https://example.com/json/001",
}


def _write(path: Path, items: list[dict]) -> Path:
    path.write_text(
        json.dumps({"events": items}, ensure_ascii=False), encoding="utf-8"
    )
    return path


def test_reads_local_file(tmp_path: Path) -> None:
    path = _write(tmp_path / "feed.json", [ITEM])

    records = JsonFeedSource("json-gz", path).fetch(now=NOW)

    assert len(records) == 1
    event = records[0].event
    assert event.id == "json-001"
    assert event.price_min_cents == 8000
    assert event.price_max_cents == 12000
    assert event.tags == ("爵士", "演出")
    assert event.geo is not None
    assert records[0].raw.source_id == "json-gz"
    assert records[0].raw.id.startswith("raw-json-gz-")


def test_naive_datetime_is_rejected(tmp_path: Path) -> None:
    bad = {**ITEM, "start_at": "2026-11-20T20:00:00"}
    path = _write(tmp_path / "feed.json", [bad])

    with pytest.raises(ValueError, match="时区"):
        JsonFeedSource("json-gz", path).fetch(now=NOW)


def test_bad_item_reports_position(tmp_path: Path) -> None:
    path = _write(tmp_path / "feed.json", [ITEM, {**ITEM, "title": ""}])

    with pytest.raises(ValueError, match="第 2 条"):
        JsonFeedSource("json-gz", path).fetch(now=NOW)


def test_missing_events_array_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "feed.json"
    path.write_text('{"items": []}', encoding="utf-8")

    with pytest.raises(ValueError, match="events"):
        JsonFeedSource("json-gz", path).fetch(now=NOW)


def test_http_source_uses_client(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://example.com/feed.json"
        return httpx.Response(200, json={"events": [ITEM]})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        source = JsonFeedSource(
            "json-gz", "https://example.com/feed.json", client=client
        )
        records = source.fetch(now=NOW)

    assert records[0].event.title == "测试活动"


def test_http_error_is_reported() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="down")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        source = JsonFeedSource(
            "json-gz", "https://example.com/feed.json", client=client
        )
        with pytest.raises(ValueError, match="抓取"):
            source.fetch(now=NOW)
