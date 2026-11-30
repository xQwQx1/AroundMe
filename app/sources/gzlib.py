"""广州图书馆活动数据源。

官方页面：`action/web/publish.do?actionCmd=listSearch`，每页 6 条，
翻页用 `offset`。列表 HTML 里直接有标题、活动时间、活动地点，
所以不需要进详情页，一次抓取就能拿到可用字段。

约定：
- 所有活动都在广州图书馆馆内，场馆坐标固定，避免逐条地理编码；
- 页面是 HTTP（HTTPS 证书主机名不匹配），只读公开列表，低频访问；
- 单条解析失败只跳过该条，不让整批失败。
"""

from __future__ import annotations

import html as html_module
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha1
from typing import Any
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

import httpx

from app.domain.enums import EventStatus, ParseStatus
from app.domain.geo import GeoPoint
from app.domain.models import Event, EventSource, RawRecord, compute_content_hash
from app.sources.common import category_for as _category_for
from app.sources.common import tags_for as _tags_for
from app.sources.seed import SeedRecord

SOURCE_ID = "gzlib"
SOURCE_NAME = "广州图书馆"
BASE_URL = "http://action.gzlib.gov.cn/action/web/publish.do"
VENUE = "广州图书馆"
ADDRESS = "广州市天河区珠江东路4号"
DISTRICT = "天河区"
CITY = "广州"
TIMEZONE = "Asia/Shanghai"

# 腾讯地理编码解析出的场馆坐标（WGS-84），已缓存，不需要逐条再查。
VENUE_GEO = GeoPoint(23.118874, 113.320626)

PAGE_SIZE = 6
# 列表页有 1700+ 页、1 万多条活动，全量抓没有必要：
# 12 页 ≈ 72 条，覆盖最近一段时间的活动，单次抓取 6 秒左右。
MAX_PAGES = 12
PAGE_DELAY_SECONDS = 0.2
REQUEST_TIMEOUT_SECONDS = 6.0

_ITEM_SPLIT = re.compile(r'<div class="item">', re.I)
_TITLE = re.compile(
    r'<div class="name">\s*<A\s+title="([^"]*)"[^>]*href="([^"]+)"',
    re.I,
)
_TIME = re.compile(r"<em>\s*活动时间：\s*</em>\s*([^<]*)", re.I)
_LOCATION = re.compile(r"<em>\s*活动地点：\s*</em>\s*(?:<b>)?([^<]*)", re.I)
_EXTERNAL_ID = re.compile(r"[?&]id=(\d+)")
_RANGE = re.compile(
    r"(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2})\s*[~～至]\s*"
    r"(?:(\d{4}-\d{2}-\d{2})\s+)?(\d{2}:\d{2})"
)


@dataclass(frozen=True)
class GzlibItem:
    title: str
    detail_url: str
    external_id: str
    start_at: datetime
    end_at: datetime | None
    location: str | None


@dataclass(frozen=True)
class GzlibSource:
    """广州图书馆适配器。client 可注入，测试时不需要网络。"""

    source_id: str = SOURCE_ID
    base_url: str = BASE_URL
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
            for page in range(self.max_pages):
                page_html = self._get_page(client, page * PAGE_SIZE)
                items = parse_items(page_html, base_url=self.base_url)
                if not items:
                    break

                for item in items:
                    record = item_to_record(item, seen_at, self.source_id)
                    if record is not None:
                        records.append(record)

                if len(items) < PAGE_SIZE:
                    break
                if page + 1 < self.max_pages:
                    time.sleep(PAGE_DELAY_SECONDS)
        finally:
            if owns_client:
                client.close()

        return records

    def _get_page(self, client: httpx.Client, offset: int) -> str:
        response = client.get(
            self.base_url,
            params={"actionCmd": "listSearch", "offset": offset},
        )
        response.raise_for_status()
        return response.text


def parse_items(page_html: str, *, base_url: str) -> list[GzlibItem]:
    """从列表页 HTML 里解析活动。单条解析失败就跳过。"""
    items: list[GzlibItem] = []
    for chunk in _ITEM_SPLIT.split(page_html)[1:]:
        parsed = _parse_item(chunk, base_url)
        if parsed is not None:
            items.append(parsed)
    return items


def _parse_item(chunk: str, base_url: str) -> GzlibItem | None:
    title_match = _TITLE.search(chunk)
    if title_match is None:
        return None

    title = html_module.unescape(title_match.group(1)).strip()
    href = html_module.unescape(title_match.group(2)).strip()
    if not title or not href:
        return None

    time_match = _TIME.search(chunk)
    if time_match is None:
        return None
    window = parse_time_range(html_module.unescape(time_match.group(1)).strip())
    if window is None:
        return None
    start_at, end_at = window

    location = None
    location_match = _LOCATION.search(chunk)
    if location_match is not None:
        location = html_module.unescape(location_match.group(1)).strip() or None

    external_match = _EXTERNAL_ID.search(href)
    if external_match is not None:
        external_id = external_match.group(1)
    else:
        # 没有 id 时用链接哈希：必须稳定，不能用内置 hash（每次进程都不同）。
        external_id = sha1(href.encode("utf-8")).hexdigest()[:16]

    try:
        detail_url = urljoin(base_url, href)
    except ValueError:
        return None

    return GzlibItem(
        title=title,
        detail_url=detail_url,
        external_id=external_id,
        start_at=start_at,
        end_at=end_at,
        location=location,
    )


def parse_time_range(text: str) -> tuple[datetime, datetime] | None:
    """解析“2026-12-27 14:30 ~ 2027-01-10 16:30”。

    结束日期省略时补开始日期；结束时间早于开始时间时视为跨天。
    """
    match = _RANGE.search(text)
    if match is None:
        return None

    start_date, start_clock, end_date, end_clock = match.groups()
    zone = ZoneInfo(TIMEZONE)
    try:
        start = datetime.strptime(
            f"{start_date} {start_clock}", "%Y-%m-%d %H:%M"
        ).replace(tzinfo=zone)
        end = datetime.strptime(
            f"{end_date or start_date} {end_clock}", "%Y-%m-%d %H:%M"
        ).replace(tzinfo=zone)
    except ValueError:
        return None

    if end < start:
        end += timedelta(days=1)
    return start, end


def item_to_record(
    item: GzlibItem, seen_at: datetime, source_id: str
) -> SeedRecord | None:
    """把一条列表项变成“原始记录 + 规范化活动”。"""
    payload: dict[str, Any] = {
        "title": item.title,
        "start_at": item.start_at.isoformat(),
        "end_at": item.end_at.isoformat() if item.end_at else None,
        "location": item.location,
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
    event = Event(
        id=event_id,
        title=item.title,
        summary=f"活动地点：{item.location}" if item.location else "",
        category=category,
        start_at=item.start_at,
        end_at=item.end_at,
        timezone=TIMEZONE,
        venue_name=VENUE,
        address=ADDRESS,
        city=CITY,
        district=DISTRICT,
        geo=VENUE_GEO,
        price_min_cents=0,
        price_max_cents=None,
        currency="CNY",
        is_free=True,
        booking_url=item.detail_url,
        organizer=SOURCE_NAME,
        tags=tags_for(item.title, category),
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


def category_for(title: str) -> str:
    """图书馆的标题大多是“栏目名+主题”，共用规则已经够用。"""
    return _category_for(title)


def tags_for(title: str, category: str) -> tuple[str, ...]:
    """图书馆活动固定带“图书馆”“免费”两个标签，其余按标题补。"""
    return _tags_for(title, category, base=("图书馆", "免费"))
