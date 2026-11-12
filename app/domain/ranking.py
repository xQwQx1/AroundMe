"""搜索排序：把“兴趣匹配、距离、可信度”折算成一个可解释的分数。

设计原则：
1. 纯函数，不碰数据库、不读配置，方便单测。
2. 每个分量单独保留，结果里能看到“为什么排这个位置”。
3. 用户没填兴趣时，兴趣分量退出计算，剩余权重重新归一化，
   避免把“没填兴趣”误判成“对什么都不感兴趣”。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from app.domain.enums import TrustLevel
from app.domain.errors import DomainValidationError
from app.domain.models import Event

# 可信度等级折算成 0-1 的分数。
TRUST_LEVEL_SCORES: dict[TrustLevel, float] = {
    TrustLevel.A: 1.0,
    TrustLevel.B: 0.8,
    TrustLevel.C: 0.6,
    TrustLevel.D: 0.4,
}

# 没有可信度评估时给中性值：不奖励，也不惩罚。
UNKNOWN_TRUST_SCORE = 0.5


@dataclass(frozen=True)
class RankingWeights:
    """三个分量的权重。不要求加起来等于 1，计算时会自动归一化。"""

    interest: float = 0.5
    distance: float = 0.3
    trust: float = 0.2

    def __post_init__(self) -> None:
        for name in ("interest", "distance", "trust"):
            value = getattr(self, name)
            if not 0 <= value <= 1:
                raise DomainValidationError(name, "权重必须在 0 到 1 之间")
        if self.interest + self.distance + self.trust <= 0:
            raise DomainValidationError("weights", "三个权重不能同时为 0")


@dataclass(frozen=True)
class EventScore:
    """一个活动的排序结果。

    总分 total 用来排序；其余字段用来解释“为什么是这个分数”。
    """

    event: Event
    distance_km: float
    matched_tags: tuple[str, ...]
    interest_score: float
    distance_score: float
    trust_score: float
    total: float


def score_event(
    event: Event,
    *,
    distance_km: float,
    radius_km: float,
    interest_weights: dict[str, float],
    weights: RankingWeights | None = None,
) -> EventScore:
    """给一个已通过硬过滤的活动打分。

    - 兴趣：命中的标签权重相加，最高 1 分（你最喜欢的兴趣命中了就是满分）。
    - 距离：线性衰减，中心 1 分，半径边界 0 分。
    - 可信度：A/B/C/D 分别是 1.0/0.8/0.6/0.4。
    """
    if distance_km < 0:
        raise DomainValidationError("distance_km", "不能为负数")
    if radius_km <= 0:
        raise DomainValidationError("radius_km", "必须大于 0")
    weights = weights or RankingWeights()

    matched_tags = tuple(sorted(tag for tag in event.tags if tag in interest_weights))
    interest_score = min(1.0, sum(interest_weights[tag] for tag in matched_tags))

    # 超出半径时距离分记为 0，而不是负数。
    distance_score = max(0.0, 1.0 - distance_km / radius_km)

    if event.trust is not None:
        trust_score = TRUST_LEVEL_SCORES[event.trust.level]
    else:
        trust_score = UNKNOWN_TRUST_SCORE

    # 只有用户给了兴趣，兴趣分量才参与计算。
    components = [(weights.distance, distance_score), (weights.trust, trust_score)]
    if interest_weights:
        components.append((weights.interest, interest_score))

    total_weight = sum(weight for weight, _ in components)
    if total_weight <= 0:
        raise DomainValidationError("weights", "参与计算的分量权重之和必须大于 0")
    total = sum(weight * score for weight, score in components) / total_weight

    return EventScore(
        event=event,
        distance_km=distance_km,
        matched_tags=matched_tags,
        interest_score=interest_score,
        distance_score=distance_score,
        trust_score=trust_score,
        total=total,
    )


def rank_scores(scores: Iterable[EventScore]) -> tuple[EventScore, ...]:
    """按总分降序排列。

    同分时依次比：距离近、开始时间早、活动 id。
    加上后两个是为了结果稳定——两次运行不会因为输入顺序不同而换位置。
    """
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
