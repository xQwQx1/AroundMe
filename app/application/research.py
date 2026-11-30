"""研究模式：LLM 扩词召回 + LLM 逐条评判。

和普通搜索的区别：
- 普通搜索只用用户这句话解析出的条件，召回一次；
- 研究模式先用 LLM 把需求扩展成更多兴趣词，各召回一次再合并，
  然后让 LLM 看着真实字段逐条打分，给出“推荐/再想想/跳过”和一句理由。

这不是“让模型联网找活动”：候选永远来自本地库（真实抓取的数据），
模型只负责扩词和排序，避免编造不存在的演出。
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

from app.application.search import search_events
from app.domain.models import Event, UserProfile, UserQuery
from app.domain.ranking import EventScore
from app.llm.client import ChatConfig
from app.llm.research import judge_candidates, expand_query

RECALL_LIMIT = 20
MAX_EXTRA_INTERESTS = 3

# 这些标签描述的是“数据来源/价格/状态”，不是兴趣，扩词时不能拿来召回。
_EXPANSION_BLOCKLIST = {
    "价格未知",
    "商业演出",
    "官方审批",
    "秀动",
    "图书馆",
    "免费",
    "广州",
    "场地",
    "文化活动",
}


@dataclass(frozen=True)
class ResearchItem:
    score: EventScore
    relevance: float | None
    verdict: str | None
    reason: str | None


@dataclass(frozen=True)
class ResearchResult:
    query: UserQuery
    items: tuple[ResearchItem, ...]
    expanded_terms: tuple[str, ...]
    warnings: tuple[str, ...]
    judged: bool


def research_events(
    db_path: Path | str,
    question: str,
    query: UserQuery,
    *,
    llm_config: ChatConfig | None,
    tags: tuple[str, ...] | list[str] = (),
    profile: UserProfile | None = None,
    now: datetime | None = None,
) -> ResearchResult:
    """先召回，再评判。LLM 不可用时退化为普通搜索。"""
    warnings: list[str] = []

    recall_query = replace(query, limit=max(RECALL_LIMIT, query.limit))
    base = search_events(db_path, recall_query, profile, now=now)

    candidates: dict[str, EventScore] = {
        item.event.id or "": item for item in base.items
    }

    expanded: list[str] = []
    plan, plan_warnings = expand_query(
        question, tags=tuple(tags), llm_config=llm_config
    )
    warnings.extend(plan_warnings)

    if llm_config is not None:
        for term in _expansion_terms(plan, tags, query):
            expanded.append(term)
            sub_query = replace(
                query,
                interests=(term,),
                limit=max(10, query.limit),
            )
            sub = search_events(db_path, sub_query, profile, now=now)
            for item in sub.items:
                candidates.setdefault(item.event.id or "", item)

    ordered = sorted(
        candidates.values(), key=lambda item: item.total, reverse=True
    )

    judgments, judge_warnings = judge_candidates(
        question,
        [_candidate_payload(item) for item in ordered[:12]],
        llm_config=llm_config,
    )
    warnings.extend(judge_warnings)

    items: list[ResearchItem] = []
    for score in ordered:
        event_id = score.event.id or ""
        judgment = judgments.get(event_id)
        items.append(
            ResearchItem(
                score=score,
                relevance=judgment.relevance if judgment else None,
                verdict=judgment.verdict if judgment else None,
                reason=judgment.reason if judgment else None,
            )
        )

    # 有评判分就按评判分排；没有的排在已评判的后面，保持原有得分顺序。
    items.sort(
        key=lambda item: (
            0 if item.relevance is not None else 1,
            -(item.relevance or 0.0),
            -item.score.total,
        )
    )

    return ResearchResult(
        query=query,
        items=tuple(items[: query.limit]),
        expanded_terms=tuple(dict.fromkeys(expanded)),
        warnings=tuple(dict.fromkeys(warnings)),
        judged=bool(judgments),
    )


def _expansion_terms(plan, tags, query: UserQuery) -> list[str]:
    """把 LLM 给的兴趣和关键词映射成库里的标签。

    标签库有限（比如没有“livehouse”），所以关键词要再做一次双向包含匹配，
    否则扩出来的词一个都用不上。
    """
    known = [tag for tag in tags if tag not in _EXPANSION_BLOCKLIST]
    terms: list[str] = []

    for interest in plan.interests:
        if interest in known and interest not in query.interests:
            terms.append(interest)

    for keyword in plan.keywords:
        for tag in known:
            if tag in query.interests or tag in terms:
                continue
            if keyword in tag or tag in keyword:
                terms.append(tag)

    # 去重并限流：扩太多次召回没有意义，还会拖慢响应。
    return list(dict.fromkeys(terms))[:MAX_EXTRA_INTERESTS]


def _candidate_payload(item: EventScore) -> dict[str, object]:
    event = item.event
    return {
        "id": event.id or "",
        "title": event.title,
        "start_at": event.start_at.isoformat(),
        "venue": event.venue_name,
        "price": _price_text(event),
        "tags": list(event.tags),
    }


def _price_text(event: Event) -> str:
    if event.is_free:
        return "免费"
    if event.price_min_cents == 0 and event.price_max_cents in (None, 0):
        return "价格未知"
    low = event.price_min_cents / 100
    if event.price_max_cents is None:
        return f"¥{low:g} 起"
    if event.price_max_cents == event.price_min_cents:
        return f"¥{low:g}"
    return f"¥{low:g}-{event.price_max_cents / 100:g}"
