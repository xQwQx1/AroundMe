from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

from app.sources.gzlib import (
    BASE_URL,
    GzlibSource,
    category_for,
    item_to_record,
    parse_items,
    parse_time_range,
    tags_for,
)
from app.sources.registry import default_sources

FIXTURE = Path(__file__).parent.parent / "fixtures" / "gzlib_page.html"
NOW = datetime(2026, 11, 18, 2, 0, tzinfo=timezone.utc)


def test_parse_items_extracts_fields() -> None:
    items = parse_items(FIXTURE.read_text(encoding="utf-8"), base_url=BASE_URL)

    assert len(items) == 2
    first = items[0]
    assert first.title == "“阅读分享”讲座：从《小王子》说起"
    assert first.external_id == "50127976"
    assert first.detail_url.startswith("http://action.gzlib.gov.cn/")
    assert first.location == "北八楼多元文化馆交流区"
    assert first.start_at.year == 2026
    assert first.end_at is not None and first.end_at.year == 2027
    assert first.start_at.tzinfo is not None


def test_parse_items_stops_on_malformed_item() -> None:
    page = '<div class="item"><div class="name">坏了</div></div>'
    assert parse_items(page, base_url=BASE_URL) == []


@pytest.mark.parametrize(
    ("text", "start", "end"),
    [
        (
            "2026-12-27 14:30 ~ 2027-01-10 16:30",
            datetime(2026, 12, 27, 14, 30),
            datetime(2027, 1, 10, 16, 30),
        ),
        (
            "2026-11-21 10:00 ~ 12:00",
            datetime(2026, 11, 21, 10, 0),
            datetime(2026, 11, 21, 12, 0),
        ),
        (
            "2026-11-21 22:00 ~ 02:00",
            datetime(2026, 11, 21, 22, 0),
            datetime(2026, 11, 22, 2, 0),
        ),
    ],
)
def test_parse_time_range(text: str, start: datetime, end: datetime) -> None:
    parsed = parse_time_range(text)

    assert parsed is not None
    assert parsed[0].replace(tzinfo=None) == start
    assert parsed[1].replace(tzinfo=None) == end


def test_parse_time_range_rejects_garbage() -> None:
    assert parse_time_range("每周末") is None
    assert parse_time_range("2026-13-01 10:00 ~ 12:00") is None


def test_item_to_record_builds_event_and_raw() -> None:
    item = parse_items(FIXTURE.read_text(encoding="utf-8"), base_url=BASE_URL)[0]

    record = item_to_record(item, NOW, source_id="gzlib")

    assert record is not None
    event = record.event
    assert event.id == "gzlib-50127976"
    assert event.venue_name == "广州图书馆"
    assert event.city == "广州"
    assert event.is_free
    assert event.price_min_cents == 0
    assert event.geo is not None
    assert event.tags[0] == "讲座"
    assert "图书馆" in event.tags
    assert event.category == "讲座"
    assert event.sources[0].source_url == item.detail_url
    assert record.raw.content_hash
    assert record.raw.source_id == "gzlib"


def test_category_and_tags_inference() -> None:
    assert category_for("亲子手工：非遗剪纸体验") == "亲子"
    assert category_for("周末电影放映") == "电影"
    assert category_for("随便一个名字") == "文化活动"

    tags = tags_for("亲子手工：非遗剪纸体验", "亲子")
    assert "亲子" in tags
    assert "免费" in tags
    assert len(tags) <= 5


def test_fetch_stops_on_short_page() -> None:
    fixture = FIXTURE.read_text(encoding="utf-8")
    requests: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(dict(request.url.params))
        return httpx.Response(200, text=fixture)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with client:
        records = GzlibSource(client=client, max_pages=3).fetch(now=NOW)

    assert len(records) == 2
    assert [item["offset"] for item in requests] == ["0"]


def test_fetch_follows_next_page_until_empty() -> None:
    fixture = FIXTURE.read_text(encoding="utf-8")
    # 拼成 6 条，模拟“第一页满、第二页空”。
    full_page = fixture + fixture + fixture
    requests: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(dict(request.url.params))
        if request.url.params.get("offset") == "0":
            return httpx.Response(200, text=full_page)
        return httpx.Response(200, text='<div class="grid"></div>')

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with client:
        records = GzlibSource(client=client, max_pages=3).fetch(now=NOW)

    assert len(records) == 6
    assert [item["offset"] for item in requests] == ["0", "6"]
    assert all(item["actionCmd"] == "listSearch" for item in requests)


def test_registry_includes_live_source_only_when_enabled() -> None:
    live_ids = {item.id for item in default_sources(include_live=True)}
    offline_ids = {item.id for item in default_sources(include_live=False)}

    assert "gzlib" in live_ids
    assert "gzlib" not in offline_ids
    gzlib = next(item for item in default_sources() if item.id == "gzlib")
    assert gzlib.kind == "html"
