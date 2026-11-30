from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

from app.sources.registry import default_sources
from app.sources.showstart import (
    BASE_URL,
    ShowstartSource,
    item_to_record,
    parse_items,
    parse_price,
    parse_show_time,
    split_city_venue,
)

FIXTURE = Path(__file__).parent.parent / "fixtures" / "showstart_list.html"
NOW = datetime(2026, 11, 18, 2, 0, tzinfo=timezone.utc)


def test_parse_items_keeps_only_guangzhou() -> None:
    items = parse_items(FIXTURE.read_text(encoding="utf-8"), base_url=BASE_URL)

    assert len(items) == 2
    assert items[0].external_id == "291573"
    assert items[0].title.startswith("守麦乐队独立民谣专场")
    assert items[0].venue_name == "游声场FreeField"
    assert items[0].city == "广州"
    assert items[0].detail_url == f"{BASE_URL}/event/291573"
    # 深圳那条被过滤掉了。
    assert all(item.city == "广州" for item in items)


def test_parse_items_skips_malformed_card() -> None:
    html = '<a href="/event/1" class="show-item item"><div class="title">坏卡片</div></a>'
    assert parse_items(html, base_url=BASE_URL) == []


@pytest.mark.parametrize(
    ("text", "low", "high", "is_free"),
    [
        ("¥49起", 4900, None, False),
        ("¥388", 38800, None, False),
        ("¥180-280", 18000, 28000, False),
        ("免费", 0, None, True),
        ("", 0, None, False),
    ],
)
def test_parse_price(text: str, low: int, high: int | None, is_free: bool) -> None:
    assert parse_price(text) == (low, high, is_free)


def test_parse_show_time_accepts_date_only() -> None:
    parsed = parse_show_time("2026/03/06")

    assert parsed is not None
    assert parsed.replace(tzinfo=None) == datetime(2026, 3, 6)
    assert parsed.tzinfo is not None
    assert parse_show_time("每周末") is None


def test_split_city_venue() -> None:
    assert split_city_venue("[广州]游声场FreeField") == ("广州", "游声场FreeField")
    assert split_city_venue("没有城市前缀") == (None, "没有城市前缀")


def test_item_to_record_builds_paid_event_with_booking_link() -> None:
    item = parse_items(FIXTURE.read_text(encoding="utf-8"), base_url=BASE_URL)[0]

    record = item_to_record(item, NOW, source_id="showstart-gz")

    assert record is not None
    event = record.event
    assert event.id == "showstart-gz-291573"
    assert event.city == "广州"
    assert event.venue_name == "游声场FreeField"
    assert event.geo is None
    assert event.is_free is False
    assert event.price_min_cents == 4900
    assert event.booking_url == f"{BASE_URL}/event/291573"
    assert "商业演出" in event.tags
    assert event.category in {"音乐", "音乐会", "演唱会"}
    assert record.raw.source_id == "showstart-gz"


def test_free_event_is_marked_free() -> None:
    items = parse_items(FIXTURE.read_text(encoding="utf-8"), base_url=BASE_URL)
    record = item_to_record(items[1], NOW, source_id="showstart-gz")

    assert record is not None
    assert record.event.is_free is True
    assert record.event.price_min_cents == 0


def test_fetch_stops_after_short_page() -> None:
    fixture = FIXTURE.read_text(encoding="utf-8")
    requests: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(dict(request.url.params))
        return httpx.Response(200, text=fixture)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with client:
        records = ShowstartSource(client=client, max_pages=3).fetch(now=NOW)

    assert len(records) == 2
    assert requests == [{"cityCode": "20", "pageNo": "1"}]


def test_registry_registers_showstart_as_live_source() -> None:
    live = {item.id for item in default_sources(include_live=True)}
    offline = {item.id for item in default_sources(include_live=False)}

    assert "showstart-gz" in live
    assert "showstart-gz" not in offline
