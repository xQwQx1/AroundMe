"""推荐排序：把多个信号折算成一个可解释的分数。

八个分量（权重参考架构文档 10.2）：
兴趣 30%、距离 20%、时间 15%、预算 10%、
可信度 10%、新鲜度 5%、新颖度 5%、热度 5%。

设计原则：
1. 纯函数，不碰数据库；
2. 用户没提供的条件（兴趣/时间窗/预算）对应分量不参与，权重重归一化，
   避免“没填预算”被当成“预算为 0”；
3. 每个分量单独保留，结果里能看到“为什么排这个位置”。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from app.domain.enums import TrustLevel
from app.domain.errors import DomainValidationError
from app.domain.models import Event, TimeWindow

TRUST_LEVEL_SCORES: dict[TrustLevel, float] = {
    TrustLevel.A: 1.0,
    TrustLevel.B: 0.8,
    TrustLevel.C: 0.6,
    TrustLevel.D: 0.4,
}

UNKNOWN_TRUST_SCORE = 0.5
NEUTRAL_POPULARITY = 0.5


@dataclass(frozen=True)
class RankingWeights:
    """八个分量的权重。不要求加起来等于 1，计算时会自动归一化。"""

    interest: float = 0.30
    distance: float = 0.20
    time: float = 0.15
    budget: float = 0.10
    trust: float = 0.10
    freshness: float = 0.05
    novelty: float = 0.05
    popularity: float = 0.05

    def __post_init__(self) -> None:
        total = 0.0
        for name in (
            "interest",
            "distance",
            "time",
            "budget",
            "trust",
            "freshness",
            "novelty",
            "popularity",
        ):
            value = getattr(self, name)
            if not 0 <= value <= 1:
                raise DomainValidationError(name, "权重必须在 0 到 1 之间")
            total += value
        if total <= 0:
            raise DomainValidationError("weights", "权重不能同时为 0")


@dataclass(frozen=True)
class EventScore:
    """一个活动的排序结果。"""

    event: Event
    distance_km: float
    matched_tags: tuple[str, ...]
    interest_score: float
    distance_score: float
    trust_score: float
    total: float
    components: dict[str, float]
    reasons: tuple[str, ...] = ()


def score_event(
    event: Event,
    *,
    distance_km: float,
    radius_km: float,
    interest_weights: dict[str, float],
    weights: RankingWeights | None = None,
    time_window: TimeWindow | None = None,
    budget_max_cents: int | None = None,
    now: datetime | None = None,
    seen_action: str | None = None,
    popularity: float | None = None,
) -> EventScore:
    """给一个已通过硬过滤的活动打分。

    seen_action 是用户对这个活动最近一次反馈（click/save/hide），用于新颖度；
    popularity 是全局热度 0-1，没数据时取中性值。
    """
    if distance_km < 0:
        raise DomainValidationError("distance_km", "不能为负数")
    if radius_km <= 0:
        raise DomainValidationError("radius_km", "必须大于 0")
    weights = weights or RankingWeights()

    matched_tags = tuple(sorted(tag for tag in event.tags if tag in interest_weights))
    interest_score = min(1.0, sum(interest_weights[tag] for tag in matched_tags))
    distance_score = max(0.0, 1.0 - distance_km / radius_km)
    trust_score = (
        TRUST_LEVEL_SCORES[event.trust.level]
        if event.trust is not None
        else UNKNOWN_TRUST_SCORE
    )

    components: list[tuple[str, float, float]] = [
        ("distance", weights.distance, distance_score),
        ("trust", weights.trust, trust_score),
        ("freshness", weights.freshness, _freshness_score(event, now)),
        ("novelty", weights.novelty, _novelty_score(seen_action)),
        ("popularity", weights.popularity, _clamp(popularity, NEUTRAL_POPULARITY)),
    ]
    if interest_weights:
        components.append(("interest", weights.interest, interest_score))
    if time_window is not None:
        components.append(("time", weights.time, _time_score(event, time_window)))
    if budget_max_cents is not None:
        components.append(
            ("budget", weights.budget, _budget_score(event, budget_max_cents))
        )

    total_weight = sum(weight for _, weight, _ in components)
    if total_weight <= 0:
        raise DomainValidationError("weights", "参与计算的分量权重之和必须大于 0")

    total = sum(weight * value for _, weight, value in components) / total_weight
    breakdown = {name: value for name, _, value in components}

    return EventScore(
        event=event,
        distance_km=distance_km,
        matched_tags=matched_tags,
        interest_score=interest_score,
        distance_score=distance_score,
        trust_score=trust_score,
        total=total,
        components=breakdown,
        reasons=_build_reasons(
            event=event,
            matched_tags=matched_tags,
            distance_km=distance_km,
            seen_action=seen_action,
            time_score=breakdown.get("time"),
        ),
    )


def rank_scores(scores: Iterable[EventScore]) -> tuple[EventScore, ...]:
    """按总分降序；同分时依次比距离、开始时间、id，保证结果稳定。"""
    return tuple(
        sorted(
            scores,
            key=lambda item: (
                -item.total,
                item.distance_km,
                item.event.start_at,
                item.event.id or "",
            ),
        )
    )


def sort_by_distance(
    scores: Iterable[EventScore], *, bucket_km: float = 0.5
) -> tuple[EventScore, ...]:
    """距离优先排序：近的在前，距离相近时兴趣命中多的在前。

    为什么要分桶而不是严格按米排：
    800 米和 810 米对用户没有区别，硬按距离排会让“更符合兴趣”的活动被挤下去。
    0.5 公里一档，档内先比命中兴趣数、再比兴趣分，最后才比精确距离。
    """
    if bucket_km <= 0:
        raise DomainValidationError("bucket_km", "必须大于 0")

    return tuple(
        sorted(
            scores,
            key=lambda item: (
                int(item.distance_km / bucket_km),
                -len(item.matched_tags),
                -item.interest_score,
                item.distance_km,
                -item.total,
                item.event.start_at,
                item.event.id or "",
            ),
        )
    )


def _time_score(event: Event, window: TimeWindow) -> float:
    start = event.start_at
    end = event.end_at if event.end_at is not None else start

    if end == start:
        # 瞬时活动：开始时间在窗口内就是满分。
        return 1.0 if window.start <= start < window.end else 0.0

    overlap_start = max(start, window.start)
    overlap_end = min(end, window.end)
    if overlap_end <= overlap_start:
        return 0.0

    duration = (end - start).total_seconds()
    overlap = (overlap_end - overlap_start).total_seconds()
    return min(1.0, overlap / duration)


def _budget_score(event: Event, budget_max_cents: int) -> float:
    """预算内为 1；越接近预算上限，分数略低，鼓励更省钱的选择。"""
    price = (
        event.price_max_cents
        if event.price_max_cents is not None
        else event.price_min_cents
    )
    if budget_max_cents <= 0:
        return 1.0 if price == 0 else 0.0
    return max(0.0, 1.0 - 0.3 * (price / budget_max_cents))


def _freshness_score(event: Event, now: datetime | None) -> float:
    """信息越新越好。没有抓取时间就按满分处理，不惩罚。"""
    if now is None or event.first_seen_at is None:
        return 1.0

    days = (now - event.first_seen_at).total_seconds() / 86400
    if days <= 7:
        return 1.0
    if days <= 30:
        return 0.8
    if days <= 90:
        return 0.6
    return 0.4


def _novelty_score(seen_action: str | None) -> float:
    """看过、收藏过、隐藏过的活动降权；隐藏最狠。"""
    if seen_action == "hide":
        return 0.0
    if seen_action in {"save", "visit"}:
        return 0.3
    if seen_action == "click":
        return 0.6
    return 1.0


def _clamp(value: float | None, default: float) -> float:
    if value is None:
        return default
    return max(0.0, min(1.0, value))


def _build_reasons(
    *,
    event: Event,
    matched_tags: tuple[str, ...],
    distance_km: float,
    seen_action: str | None,
    time_score: float | None,
) -> tuple[str, ...]:
    reasons: list[str] = []

    if matched_tags:
        reasons.append("命中兴趣：" + "、".join(matched_tags))
    if distance_km <= 1.0:
        reasons.append("步行可达")
    else:
        reasons.append(f"距离 {distance_km:.1f} 公里")
    if event.trust is not None:
        reasons.append(f"可信度 {event.trust.level.value}")
    if time_score is not None and time_score >= 0.99:
        reasons.append("时间刚好在范围内")
    if seen_action == "hide":
        reasons.append("你之前隐藏过")

    return tuple(reasons[:4])
