"""联网线索：Tavily 搜索 → LLM 抽取 → 评判前的“外部候选”。

刻意和主库分开：
- 结果不写 event 表，只作为“线索”返回，用户确认后才走 POST /events 入库；
- 每条线索都必须能指回一个搜索结果链接，避免模型编造来源；
- 有每日调用上限，防止一次手滑把免费额度刷完。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from app.application.errors import WebSearchError, WebSearchUnavailableError
from app.infra.websearch import TavilyClient, WebResult
from app.llm.client import ChatConfig, chat_json
from app.llm.errors import LlmError
from app.llm.prompts import build_web_extract_messages
from app.llm.schema import WebLead, WebLeadBatch

DEFAULT_CITY = "广州"
MAX_LEADS = 8

_daily: dict[str, object] = {"day": None, "count": 0}


@dataclass(frozen=True)
class WebLeadRecord:
    title: str
    start_at: datetime | None
    end_at: datetime | None
    venue_name: str | None
    address: str | None
    price_text: str | None
    summary: str
    booking_url: str | None
    source_title: str
    source_url: str
    confidence: float


@dataclass(frozen=True)
class WebResearchResult:
    leads: tuple[WebLeadRecord, ...]
    queries: tuple[str, ...]
    warnings: tuple[str, ...]
    results_count: int


def reset_daily_quota() -> None:
    """测试用：清掉当天的计数。"""
    _daily["day"] = None
    _daily["count"] = 0


def web_research(
    question: str,
    *,
    city_name: str = DEFAULT_CITY,
    searcher: TavilyClient | None,
    llm_config: ChatConfig | None,
    now: datetime | None = None,
    max_results: int = 5,
    daily_limit: int = 30,
    client=None,
) -> WebResearchResult:
    """搜一轮、抽一轮，返回未核实的外部线索。"""
    if searcher is None:
        raise WebSearchUnavailableError(
            "没有配置 Tavily key，联网线索不可用。"
            "请在 .env 设置 AROUNDME_TAVILY_API_KEY。"
        )
    if llm_config is None:
        raise WebSearchError("联网线索需要 LLM：请先启用 AROUNDME_ENABLE_LLM")

    moment = now or datetime.now(timezone.utc)
    _consume_quota(daily_limit)

    stamp = moment.astimezone(ZoneInfo("Asia/Shanghai")).strftime("%Y年%m月")
    query = " ".join(
        part
        for part in (city_name, question.strip(), stamp, "周末 活动 演出 展览")
        if part
    )
    results = searcher.search(query, max_results=max_results)
    if not results:
        return WebResearchResult(
            leads=(),
            queries=(query,),
            warnings=("搜索引擎没有返回结果，换个说法再试。",),
            results_count=0,
        )

    materials = [
        {"title": item.title, "url": item.url, "content": item.content}
        for item in results
    ]

    warnings: list[str] = []
    try:
        raw = chat_json(
            llm_config,
            build_web_extract_messages(
                question,
                materials,
                now=moment,
                city_name=city_name,
            ),
            client=client,
        )
        batch = WebLeadBatch.model_validate({"leads": raw.get("leads") or []})
    except (LlmError, ValidationError) as exc:
        return WebResearchResult(
            leads=(),
            queries=(query,),
            warnings=(f"线索抽取失败：{exc}",),
            results_count=len(results),
        )

    leads = _to_records(
        batch.leads, results, min_year=moment.year, min_date=moment.date()
    )
    if not leads:
        warnings.append("搜索结果里没有抽到可用活动，可能都是攻略或旧闻。")

    dropped = len(batch.leads) - len(leads)
    if dropped:
        warnings.append(
            f"有 {dropped} 条线索缺少有效来源或时间明显过期，已丢弃"
        )

    return WebResearchResult(
        leads=tuple(leads[:MAX_LEADS]),
        queries=(query,),
        warnings=tuple(warnings),
        results_count=len(results),
    )


def _to_records(
    leads: list[WebLead],
    results: list[WebResult],
    *,
    min_year: int,
    min_date,
) -> list[WebLeadRecord]:
    zone = ZoneInfo("Asia/Shanghai")
    records: list[WebLeadRecord] = []
    seen: set[tuple[str, str]] = set()

    for lead in leads:
        if lead.source_index >= len(results):
            continue
        source = results[lead.source_index]

        start = _localize(lead.start_at, zone)
        end = _localize(lead.end_at, zone)
        # 模型经常把“本周六”猜成去年；早于当前年份的直接丢掉，别让它污染结果。
        if start is not None and start.year < min_year:
            continue
        # 已经过去的活动对用户没有意义，同样丢掉。
        if start is not None and start.date() < min_date:
            continue
        if start is not None and end is not None and end < start:
            end = None

        key = (lead.title, start.date().isoformat() if start else "")
        if key in seen:
            continue
        seen.add(key)

        booking = lead.booking_url if _is_http(lead.booking_url) else source.url
        records.append(
            WebLeadRecord(
                title=lead.title,
                start_at=start,
                end_at=end,
                venue_name=lead.venue_name,
                address=lead.address,
                price_text=lead.price_text,
                summary=lead.summary,
                booking_url=booking,
                source_title=source.title,
                source_url=source.url,
                confidence=lead.confidence,
            )
        )
    return records


def _localize(value: datetime | None, zone: ZoneInfo) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=zone)
    return value.astimezone(zone)


def _is_http(value: str | None) -> bool:
    if not value:
        return False
    return value.startswith("http://") or value.startswith("https://")


def _consume_quota(limit: int) -> None:
    today = date.today().isoformat()
    if _daily["day"] != today:
        _daily["day"] = today
        _daily["count"] = 0
    count = int(_daily["count"])  # type: ignore[arg-type]
    if count >= limit:
        raise WebSearchError(
            f"今天的联网检索次数已用完（{limit} 次），明天再试或调大 "
            "AROUNDME_WEB_SEARCH_DAILY_LIMIT"
        )
    _daily["count"] = count + 1
