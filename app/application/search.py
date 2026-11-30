"""搜索编排：取候选 → 硬过滤 → 打分排序 → 截断。

分层约定：
- 数据库只负责“取出一座城市的活动”，不做业务判断；
- 硬过滤和排序都在这里用领域函数完成，逻辑一目了然；
- 每个被排除的活动都会计数，方便解释“为什么只剩这几条”。
"""

from __future__ import annotations

import sqlite3
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from app.application.errors import DatabaseNotReadyError
from app.domain.diversity import diversify
from app.domain.enums import EventStatus
from app.domain.geo import haversine_km
from app.domain.models import Event, UserProfile, UserQuery
from app.domain.ranking import (
    EventScore,
    RankingWeights,
    rank_scores,
    score_event,
    sort_by_distance,
)
from app.infra.db.connection import connect
from app.infra.db.repositories.event_repo import EventRepository


@dataclass(frozen=True)
class SearchStats:
    """这次搜索的漏斗数据。

    排除计数按“第一个不满足的条件”归类：
    一个活动既超距离又超预算，只记在 excluded_distance 里。
    """

    candidates: int
    matched: int
    excluded_status: int = 0
    excluded_no_geo: int = 0
    excluded_distance: int = 0
    excluded_price: int = 0
    excluded_time: int = 0


@dataclass(frozen=True)
class SearchResult:
    query: UserQuery
    items: tuple[EventScore, ...]
    stats: SearchStats


def search_events(
    db_path: Path | str,
    query: UserQuery,
    profile: UserProfile | None = None,
    *,
    weights: RankingWeights | None = None,
    seen_actions: dict[str, str] | None = None,
    popularity: dict[str, float] | None = None,
    diversify_results: bool = False,
    sort_mode: str = "relevance",
    now: datetime | None = None,
) -> SearchResult:
    """按查询条件搜索活动，返回排好序的结果和漏斗统计。

    seen_actions / popularity 来自反馈表，用于新颖度和热度；
    diversify_results 打开后会限制同类/同场馆的数量。
    sort_mode="distance" 时改成“距离优先、兴趣次之”，默认仍按综合得分。
    """
    path = Path(db_path)
    if not path.exists():
        raise DatabaseNotReadyError(f"数据库不存在：{path}")

    try:
        conn = connect(path)
    except sqlite3.Error as exc:
        raise DatabaseNotReadyError(f"无法打开数据库：{path}") from exc

    try:
        events = EventRepository(conn).list_city_events(query.city)
    except sqlite3.Error as exc:
        raise DatabaseNotReadyError("数据库尚未初始化，请先运行 init-db") from exc
    finally:
        conn.close()

    interest_weights = _effective_interests(query, profile)
    weights = weights or RankingWeights()
    moment = now or datetime.now(timezone.utc)

    excluded: Counter[str] = Counter()
    scored: list[EventScore] = []

    for event in events:
        if event.status is not EventStatus.ACTIVE:
            excluded["excluded_status"] += 1
            continue

        # 没有坐标的活动无法参与距离搜索。
        if event.geo is None:
            excluded["excluded_no_geo"] += 1
            continue

        distance_km = haversine_km(query.center, event.geo)
        if distance_km > query.radius_km:
            excluded["excluded_distance"] += 1
            continue

        if (
            query.budget_max_cents is not None
            and _max_price(event) > query.budget_max_cents
        ):
            excluded["excluded_price"] += 1
            continue

        if query.time_window is not None and not event.overlaps(query.time_window):
            excluded["excluded_time"] += 1
            continue

        scored.append(
            score_event(
                event,
                distance_km=distance_km,
                radius_km=query.radius_km,
                interest_weights=interest_weights,
                weights=weights,
                time_window=query.time_window,
                budget_max_cents=query.budget_max_cents,
                now=moment,
                seen_action=(seen_actions or {}).get(event.id or ""),
                popularity=(popularity or {}).get(event.id or ""),
            )
        )

    ranked = rank_scores(scored)
    if sort_mode == "distance":
        ranked = sort_by_distance(ranked)
    if diversify_results:
        items = diversify(ranked, limit=query.limit)
    else:
        items = ranked[: query.limit]

    stats = SearchStats(
        candidates=len(events),
        matched=len(ranked),
        **excluded,
    )
    return SearchResult(query=query, items=items, stats=stats)


def _effective_interests(
    query: UserQuery, profile: UserProfile | None
) -> dict[str, float]:
    """决定用哪些兴趣来打分。

    查询里写了兴趣，就以查询为准（再用画像里的权重加权）；
    查询里没写，才回退到画像。返回空字典表示“用户这次没表达兴趣”。
    """
    if query.interests:
        profile_weights = profile.interest_weights if profile else {}
        return {tag: profile_weights.get(tag, 1.0) for tag in query.interests}
    if profile is not None:
        return profile.interest_weights
    return {}


def _max_price(event: Event) -> int:
    """判断“去得起”用价格上限；没有上限时用下限。"""
    if event.price_max_cents is not None:
        return event.price_max_cents
    return event.price_min_cents
