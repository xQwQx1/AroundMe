"""秀动（showstart）广州演出数据源。

为什么选它：大麦、猫眼没有公开接口，广州大剧院官网改版后列表失效；
秀动是 livehouse / 独立音乐 / 小剧场演出的主要售票平台，
列表页服务端直出 HTML，一次请求就能拿到标题、艺人、票价、时间、场馆和购票链接。

约定：
- 只抓公开列表页，低频、带延时，不登录、不碰订单接口；
- 城市固定广州（cityCode=20），列表里出现别的城市就跳过；
- 列表没有街道地址和坐标，先留空，抓取后由“补坐标”流程按场馆名解析；
- 单条解析失败只跳过该条，不让整批失败。
"""

from __future__ import annotations

import html as html_module
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from app.domain.enums import EventStatus, ParseStatus
from app.domain.models import Event, EventSource, RawRecord, compute_content_hash
from app.sources.common import category_for, tags_for
from app.sources.seed import SeedRecord

SOURCE_ID = "showstart-gz"
SOURCE_NAME = "秀动广州"
BASE_URL = "https://www.showstart.com"
LIST_URL = f"{BASE_URL}/event/list"
CITY = "广州"
CITY_CODE = "20"
TIMEZONE = "Asia/Shanghai"
PAGE_SIZE = 20
MAX_PAGES = 2
PAGE_DELAY_SECONDS = 0.3
REQUEST_TIMEOUT_SECONDS = 10.0

_CARD_SPLIT = re.compile(r'<a href="/event/')
_TITLE = re.compile(r'class="title">([^<]*)</div>')
_ARTIST = re.compile(r'class="artist">艺人：([^<]*)</div>')
_PRICE = re.compile(r'class="price">价格：<span>([^<]*)</span>')
_TIME = re.compile(r'class="time">时间：([^<]*)</div>')
_ADDR = re.compile(r'class="addr">(?:<i[^>]*></i>)?([^<]*)</div>')
_CITY_PREFIX = re.compile(r"^\[([^\]]+)\]\s*(.+)$")
_PRICE_NUMBER = re.compile(r"(\d+(?:\.\d+)?)")


@dataclass(frozen=True)
class ShowItem:
    external_id: str
    title: str
    artist: str | None
    price_text: str
    start_at: datetime
    city: str
    venue_name: str
    detail_url: str

    @property
    def is_free(self) -> bool:
        return "免费" in self.price_text and not _PRICE_NUMBER.search(self.price_text)


@dataclass(frozen=True)
class ShowstartSource:
    """秀动广州列表适配器。client 可注入，测试时不需要网络。"""

    source_id: str = SOURCE_ID
    list_url: str = LIST_URL
    city_code: str = CITY_CODE
    max_pages: int = MAX_PAGES
    timeout: float = REQUEST_TIMEOUT_SECONDS
    client: httpx.Client | None = None

    def fetch(self, *, now: datetime | None = None) -> list[SeedRecord]:
        seen_at = now or datetime.now(timezone.utc)
        client = self.client or httpx.Client(
            timeout=self.timeout,
            follow_redirects=True,
            headers={"User-Agent": "AroundMe/0.1 (local personal use)"},
        )
        owns_client = self.client is None

        records: list[SeedRecord] = []
        try:
            for page in range(1, self.max_pages + 1):
                page_html = self._get_page(client, page)
                items = parse_items(page_html, base_url=BASE_URL)
                if not items:
                    break

                for item in items:
                    record = item_to_record(item, seen_at, self.source_id)
                    if record is not None:
                        records.append(record)

                if len(items) < PAGE_SIZE:
                    break
                if page < self.max_pages:
                    time.sleep(PAGE_DELAY_SECONDS)
        finally:
            if owns_client:
                client.close()

        return records

    def _get_page(self, client: httpx.Client, page: int) -> str:
        response = client.get(
            self.list_url,
            params={"cityCode": self.city_code, "pageNo": page},
        )
        response.raise_for_status()
        return response.text


def parse_items(page_html: str, *, base_url: str) -> list[ShowItem]:
    """从列表页 HTML 里解析演出。单条解析失败就跳过。"""
    items: list[ShowItem] = []
    for chunk in _CARD_SPLIT.split(page_html)[1:]:
        parsed = _parse_card(chunk, base_url)
        if parsed is not None:
            items.append(parsed)
    return items


def _parse_card(chunk: str, base_url: str) -> ShowItem | None:
    id_match = re.match(r"(\d+)", chunk)
    title_match = _TITLE.search(chunk)
    time_match = _TIME.search(chunk)
    addr_match = _ADDR.search(chunk)
    if id_match is None or title_match is None or time_match is None:
        return None
    if addr_match is None:
        return None

    title = html_module.unescape(title_match.group(1)).strip()
    start_at = parse_show_time(html_module.unescape(time_match.group(1)).strip())
    if not title or start_at is None:
        return None

    addr = html_module.unescape(addr_match.group(1)).strip()
    city, venue = split_city_venue(addr)
    if city != CITY or not venue:
        return None

    artist_match = _ARTIST.search(chunk)
    artist = html_module.unescape(artist_match.group(1)).strip() if artist_match else ""
    price_match = _PRICE.search(chunk)
    price_text = (
        html_module.unescape(price_match.group(1)).strip() if price_match else ""
    )

    external_id = id_match.group(1)
    return ShowItem(
        external_id=external_id,
        title=title,
        artist=artist or None,
        price_text=price_text,
        start_at=start_at,
        city=city,
        venue_name=venue,
        detail_url=f"{base_url}/event/{external_id}",
    )


def parse_show_time(text: str) -> datetime | None:
    """解析“2026/03/06 20:00”或“2026/03/06”。"""
    zone = ZoneInfo(TIMEZONE)
    for pattern in ("%Y/%m/%d %H:%M", "%Y/%m/%d", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, pattern).replace(tzinfo=zone)
        except ValueError:
            continue
    return None


def split_city_venue(text: str) -> tuple[str | None, str]:
    """把“[广州]游声场FreeField”拆成城市和场馆名。"""
    match = _CITY_PREFIX.match(text)
    if match is None:
        return None, text.strip()
    return match.group(1).strip(), match.group(2).strip()


def parse_price(text: str) -> tuple[int, int | None, bool]:
    """把“¥49起”“¥180-280”“免费”解析成（最低价, 最高价, 是否免费）。

    解析不出价格时返回 (0, None, False)：价格未知，不假装免费。
    """
    if "免费" in text and not _PRICE_NUMBER.search(text):
        return 0, None, True

    numbers = [float(value) for value in _PRICE_NUMBER.findall(text)]
    if not numbers:
        return 0, None, False

    low = int(round(min(numbers) * 100))
    high = int(round(max(numbers) * 100)) if len(numbers) > 1 else None
    return low, high, False


def item_to_record(
    item: ShowItem, seen_at: datetime, source_id: str
) -> SeedRecord | None:
    """把一条列表项变成“原始记录 + 规范化活动”。"""
    price_min, price_max, is_free = parse_price(item.price_text)
    payload: dict[str, Any] = {
        "title": item.title,
        "artist": item.artist,
        "start_at": item.start_at.isoformat(),
        "venue": item.venue_name,
        "price": item.price_text,
        "url": item.detail_url,
    }
    content_hash = compute_content_hash(payload)
    raw_record_id = f"raw-{source_id}-{content_hash[:16]}"
    event_id = f"{source_id}-{item.external_id}"

    raw = RawRecord(
        id=raw_record_id,
        source_id=source_id,
        external_id=item.external_id,
        fetched_at=seen_at,
        payload=payload,
        content_hash=content_hash,
        source_url=item.detail_url,
        parse_status=ParseStatus.PARSED,
    )

    category = category_for(item.title)
    base = ("商业演出", "秀动")
    if price_min == 0 and not is_free:
        base = ("商业演出", "秀动", "价格未知")
    tags = tags_for(item.title, category, base=base)

    summary_parts = []
    if item.artist:
        summary_parts.append(f"艺人：{item.artist}")
    summary_parts.append(f"票价：{item.price_text or '未知'}")

    event = Event(
        id=event_id,
        title=item.title,
        summary="；".join(summary_parts),
        category=category,
        start_at=item.start_at,
        end_at=None,
        timezone=TIMEZONE,
        venue_name=item.venue_name,
        address=None,
        city=CITY,
        district=None,
        geo=None,
        price_min_cents=price_min,
        price_max_cents=price_max,
        currency="CNY",
        is_free=is_free,
        booking_url=item.detail_url,
        organizer=item.artist or SOURCE_NAME,
        tags=tuple(tags),
        sources=(
            EventSource(
                source_id=source_id,
                external_id=item.external_id,
                raw_record_id=raw_record_id,
                source_url=item.detail_url,
                match_confidence=1.0,
            ),
        ),
        status=EventStatus.ACTIVE,
        first_seen_at=seen_at,
        last_seen_at=seen_at,
    )

    return SeedRecord(raw=raw, event=event)
