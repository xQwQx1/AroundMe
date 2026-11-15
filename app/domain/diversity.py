"""多样性重排：避免一屏全是同一类活动。

规则：
- 同类别最多 2 条；
- 同场馆最多 1 条；
- 凑不够 limit 就算了，不拿违反规则的结果去填。

为什么宁可少给？因为“多一条重复”比“少一条”更伤害体验。
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable

from app.domain.ranking import EventScore


def diversify(
    scores: Iterable[EventScore],
    *,
    limit: int,
    max_per_category: int = 2,
    max_per_venue: int = 1,
) -> tuple[EventScore, ...]:
    kept: list[EventScore] = []
    categories: Counter[str] = Counter()
    venues: Counter[str] = Counter()

    for score in scores:
        if len(kept) >= limit:
            break

        category = score.event.category
        venue = score.event.venue_name

        if category is not None and categories[category] >= max_per_category:
            continue
        if venue is not None and venues[venue] >= max_per_venue:
            continue

        kept.append(score)
        if category is not None:
            categories[category] += 1
        if venue is not None:
            venues[venue] += 1

    return tuple(kept)
