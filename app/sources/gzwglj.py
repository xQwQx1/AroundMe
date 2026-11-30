"""广州市文化广电旅游局「行政许可事项（营业性演出）」数据源。

为什么是它，而不是省文旅厅的审批公示：
- 省厅那一栏多是深圳、珠海、湛江等地的涉外演出，连续几十条里没有广州；
- 广州本地的营业性演出由市局审批，每周发一条汇总，
  一条页面里就是一张表，含许可编号、许可对象、许可事项、演出地址、演出时间。

这是目前能免费拿到的、最完整的广州商业演出官方清单。
它的边界也要说清楚：
- 只有“审批通过”这件事，没有海报、简介、票价和余票；
- 演出地址是申报单位/场馆名称，不一定带门牌号，坐标靠抓取后补；
- 同一场演出可能因为变更、增加场次出现多行，靠许可编号和去重逻辑收敛。
"""

from __future__ import annotations

import html as html_module
import re
import time
from dataclasses import dataclass
from datetime import datetime, time as clock_time, timezone
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from app.domain.enums import EventStatus, ParseStatus
from app.domain.models import Event, EventSource, RawRecord, compute_content_hash
from app.sources.common import category_for, tags_for
from app.sources.seed import SeedRecord

SOURCE_ID = "gzwglj"
SOURCE_NAME = "广州市文广旅局演出审批"
BASE_URL = "http://wglj.gz.gov.cn"
LIST_URL = f"{BASE_URL}/zwgk/xyxxsgs/xzxk/index.html"
CITY = "广州"
TIMEZONE = "Asia/Shanghai"
MAX_PAGES = 1
REQUEST_TIMEOUT_SECONDS = 10.0
DETAIL_DELAY_SECONDS = 0.2

_POST_LINK = re.compile(
    r'<a[^>]+href="([^"]*/content/post_(\d+)\.html)"[^>]*>(.*?)</a>', re.S
)
_TABLE = re.compile(r"(?is)<table.*?</table>")
_ROW = re.compile(r"(?is)<tr[^>]*>(.*?)</tr>")
_CELL = re.compile(r"(?is)<t[dh][^>]*>(.*?)</t[dh]>")
_TAG = re.compile(r"(?s)<[^>]+>")
_PERIOD = re.compile(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日")
_HEADER_LABELS = ("序号", "许可编号", "许可对象", "许可事项", "演出地址", "演出时间")


@dataclass(frozen=True)
class ShowApproval:
    permit_no: str
    organizer: str | None
    item: str
    venue: str | None
    start_at: datetime
    end_at: datetime
    post_url: str


@dataclass(frozen=True)
class GzwgljSource:
    """市局审批表适配器。client 可注入，测试时不需要网络。"""

    source_id: str = SOURCE_ID
    list_url: str = LIST_URL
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
        seen_permits: set[str] = set()
        try:
            for page in range(1, self.max_pages + 1):
                page_html = self._get_page(client, page)
                links = parse_list(page_html)
                if not links:
                    break

                for url, _post_id in links:
                    detail_html = self._get_detail(client, url)
                    if detail_html is None:
                        continue

                    for approval in parse_approvals(detail_html, post_url=url):
                        if approval.permit_no in seen_permits:
                            continue
                        seen_permits.add(approval.permit_no)
                        record = approval_to_record(
                            approval, seen_at, self.source_id
                        )
                        if record is not None:
                            records.append(record)
                    time.sleep(DETAIL_DELAY_SECONDS)

                if page < self.max_pages:
                    time.sleep(DETAIL_DELAY_SECONDS)
        finally:
            if owns_client:
                client.close()

        return records

    def _get_page(self, client: httpx.Client, page: int) -> str:
        url = self.list_url if page == 1 else self._page_url(page)
        response = client.get(url)
        response.raise_for_status()
        return response.text

    def _page_url(self, page: int) -> str:
        return self.list_url.replace("index.html", f"index_{page}.html")

    def _get_detail(self, client: httpx.Client, url: str) -> str | None:
        try:
            response = client.get(url)
            response.raise_for_status()
        except httpx.HTTPError:
            return None
        return response.text


def parse_list(page_html: str) -> list[tuple[str, str]]:
    """只留“营业性演出”的周报，跳过经纪机构许可之类的其它公告。"""
    links: list[tuple[str, str]] = []
    for match in _POST_LINK.finditer(page_html):
        url, post_id = match.group(1), match.group(2)
        title = _text(match.group(3))
        if "营业性演出" not in title:
            continue
        # 同一个栏目里还有《营业性演出许可证》的机构公示，不是演出清单。
        if "经纪机构" in title or "许可证" in title:
            continue
        links.append((url, post_id))
    return links


def parse_approvals(html: str, *, post_url: str) -> list[ShowApproval]:
    """把页面里的表格解析成一行一条审批记录。

    表头按列名定位，不写死列序号：站点调整列顺序也不会解析错。
    """
    table = _TABLE.search(html)
    if table is None:
        return []

    rows = _ROW.findall(table.group(0))
    if not rows:
        return []

    columns: dict[str, int] = {}
    approvals: list[ShowApproval] = []
    for row_html in rows:
        cells = [_text(cell) for cell in _CELL.findall(row_html)]
        if not cells:
            continue

        if not columns:
            for index, cell in enumerate(cells):
                if cell in _HEADER_LABELS:
                    columns[cell] = index
            continue

        approval = _row_to_approval(cells, columns, post_url)
        if approval is not None:
            approvals.append(approval)

    return approvals


def _row_to_approval(
    cells: list[str], columns: dict[str, int], post_url: str
) -> ShowApproval | None:
    permit_no = _cell(cells, columns, "许可编号")
    period_text = _cell(cells, columns, "演出时间")
    if not permit_no or not period_text:
        return None

    window = parse_period(period_text)
    if window is None:
        return None

    return ShowApproval(
        permit_no=permit_no,
        organizer=_optional(_cell(cells, columns, "许可对象")),
        item=_cell(cells, columns, "许可事项") or "",
        venue=_optional(_cell(cells, columns, "演出地址")),
        start_at=window[0],
        end_at=window[1],
        post_url=post_url,
    )


def parse_period(text: str) -> tuple[datetime, datetime] | None:
    """解析“2026年12月12日至2026年12月12日”。

    只有日期时按“当天全天”处理：0:00 开始、23:59 结束。
    这样用户按任意时间段搜索都能命中，而不会被 0 点这个假时刻漏掉。
    """
    dates = _PERIOD.findall(text)
    if not dates:
        return None

    zone = ZoneInfo(TIMEZONE)
    try:
        start = datetime(
            int(dates[0][0]), int(dates[0][1]), int(dates[0][2]), tzinfo=zone
        )
        last = datetime(
            int(dates[-1][0]), int(dates[-1][1]), int(dates[-1][2]), tzinfo=zone
        )
    except ValueError:
        return None

    if last < start:
        return None
    return start, datetime.combine(last.date(), clock_time(23, 59), tzinfo=zone)


def show_title(item: str) -> str:
    """从“许可事项”里取出演出名。

    注册审批的写法很随意，但大多以“到某某场馆演出《某某》”结尾，
    所以优先取最后一个“演出”后面的内容；取不到就退回整段（截断）。
    """
    text = item.strip()
    if "演出" in text:
        tail = text.rsplit("演出", 1)[1].strip()
        cleaned = _unwrap(tail)
        if len(cleaned) >= 4:
            return cleaned[:100]

    cleaned = _unwrap(text)
    return (cleaned or text)[:100]


def has_show_name(item: str) -> bool:
    """判断这条审批有没有“演出名”。

    大量条目只写“某艺人一行 N 人到某公司演出”，这是人员备案，不是一场
    有名字的演出。把它当活动标题入库，搜索里就会出现一串人名，属于噪声。
    """
    text = item.strip()
    if not text:
        return False

    if "《" in text or "（" in text or "(" in text:
        return True

    if "演出" not in text:
        return False

    tail = _unwrap(text.rsplit("演出", 1)[1])
    if len(tail) < 4:
        return False
    # “一行 27 人”这类描述说明它只是人员/场次备案。
    if "一行" in tail and "人" in tail:
        return False
    return True


def _unwrap(text: str) -> str:
    """去掉一层层成对的括号/书名号/引号。

    不能直接用 strip("《》")：那会把“《爱乐之城》经典…”开头的书名号也削掉，
    留下一个孤零零的右括号。这里只削“首尾配对”的那一层。
    """
    text = text.strip().strip("：:。，, ")
    pairs = (
        ("（", "）"),
        ("(", ")"),
        ("《", "》"),
        ("〈", "〉"),
        ("“", "”"),
        ('"', '"'),
        ("'", "'"),
    )
    changed = True
    while changed:
        changed = False
        for left, right in pairs:
            if (
                text.startswith(left)
                and text.endswith(right)
                and len(text) > len(left) + len(right)
            ):
                text = text[len(left) : -len(right)].strip()
                changed = True
    return text


def approval_to_record(
    approval: ShowApproval, seen_at: datetime, source_id: str
) -> SeedRecord | None:
    if not has_show_name(approval.item):
        return None

    title = show_title(approval.item)
    if not title:
        return None

    payload: dict[str, Any] = {
        "title": title,
        "permit_no": approval.permit_no,
        "start_at": approval.start_at.isoformat(),
        "end_at": approval.end_at.isoformat(),
        "venue": approval.venue,
        "organizer": approval.organizer,
        "item": approval.item,
    }
    content_hash = compute_content_hash(payload)
    raw_record_id = f"raw-{source_id}-{content_hash[:16]}"
    event_id = f"{source_id}-{approval.permit_no}"

    raw = RawRecord(
        id=raw_record_id,
        source_id=source_id,
        external_id=approval.permit_no,
        fetched_at=seen_at,
        payload=payload,
        content_hash=content_hash,
        source_url=approval.post_url,
        parse_status=ParseStatus.PARSED,
    )

    category = category_for(title)
    # “价格未知”放在基础标签里，避免被标题关键词挤出 5 个标签的上限。
    tags = tags_for(
        title, category, base=("商业演出", "官方审批", "价格未知")
    )

    summary_parts = []
    if approval.organizer:
        summary_parts.append(f"举办单位：{approval.organizer}")
    if approval.venue:
        summary_parts.append(f"演出地址：{approval.venue}")
    summary_parts.append(f"许可编号：{approval.permit_no}")

    event = Event(
        id=event_id,
        title=title,
        summary="；".join(summary_parts),
        category=category,
        start_at=approval.start_at,
        end_at=approval.end_at,
        timezone=TIMEZONE,
        venue_name=approval.venue,
        address=approval.venue,
        city=CITY,
        district=None,
        geo=None,
        price_min_cents=0,
        price_max_cents=None,
        currency="CNY",
        is_free=False,
        booking_url=approval.post_url,
        organizer=approval.organizer,
        tags=tuple(tags),
        sources=(
            EventSource(
                source_id=source_id,
                external_id=approval.permit_no,
                raw_record_id=raw_record_id,
                source_url=approval.post_url,
                match_confidence=1.0,
            ),
        ),
        status=EventStatus.ACTIVE,
        first_seen_at=seen_at,
        last_seen_at=seen_at,
    )

    return SeedRecord(raw=raw, event=event)


def _cell(cells: list[str], columns: dict[str, int], name: str) -> str | None:
    index = columns.get(name)
    if index is None or index >= len(cells):
        return None
    value = cells[index].strip()
    return value or None


def _text(fragment: str) -> str:
    """去标签、解实体、合并空白。表格单元格里常有多余换行。"""
    text = _TAG.sub(" ", fragment)
    text = html_module.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _optional(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    return value or None
