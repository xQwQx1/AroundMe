"""活动去重：判断两条记录是不是同一场活动，以及如何合并。

保守原则：**宁可漏合并，不可错合并**。
把两场不同活动合成一场，用户会看到错的时间或地点，比多出一条重复记录严重得多。

所以分两步：
1. 硬门槛：同城、时间接近、地点不冲突。任一不过，直接判为两条不同活动。
2. 软相似度：标题、时间、地点加权打分，超过阈值才合并。

这里全是纯函数，不碰数据库，阈值和权重都能单独调、单独测。
"""

from __future__ import annotations

import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from difflib import SequenceMatcher

from app.domain.enums import EventStatus
from app.domain.geo import haversine_km
from app.domain.models import Event, EventSource

# 两条记录的开始时间超过这个间隔，就不可能是同一场活动。
MAX_START_GAP_HOURS = 36

# 都有坐标时，距离超过这个值就不可能是同一场地。
MAX_PLACE_DISTANCE_KM = 3.0

# 加权相似度达到这个分数才合并。调高更保守，调低更容易合并。
DUPLICATE_THRESHOLD = 0.72

TITLE_WEIGHT = 0.55
TIME_WEIGHT = 0.25
PLACE_WEIGHT = 0.20

# 场地名相似度低于这个值，且没有坐标可佐证时，判为不同场地。
MIN_VENUE_SIMILARITY = 0.6


@dataclass(frozen=True)
class MatchResult:
    """两条记录的相似度判断结果。"""

    score: float
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class DuplicateMatch:
    """在候选池里找到的最相似活动。"""

    event: Event
    score: float
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class MergeOutcome:
    """合并结果。

    event 是合并后的规范活动；filled_fields 是从新来源补上的字段；
    conflicts 是两边都有值但不一致的字段（保留原有值）。
    """

    event: Event
    filled_fields: tuple[str, ...]
    conflicts: tuple[str, ...]


def normalize_title(text: str) -> str:
    """统一大小写、全半角和标点，只留下文字和数字。

    这样“广州爵士夜：三重奏”和“广州爵士夜 三重奏”会被当成同一个标题。
    """
    normalized = unicodedata.normalize("NFKC", text).lower()
    return "".join(char for char in normalized if char.isalnum())


def title_similarity(left: str, right: str) -> float:
    """用最长公共子序列的比例衡量标题相似度，取值 0-1。

    选它而不是编辑距离，是因为它对“少几个字”比较宽容，
    正好适合“标题被不同平台截断或加前缀”的情况。
    """
    a, b = normalize_title(left), normalize_title(right)
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def time_similarity(left: datetime, right: datetime) -> float:
    """开始时间越接近分数越高：半小时内满分，36 小时外 0 分。"""
    diff_seconds = abs((left - right).total_seconds())
    if diff_seconds <= 30 * 60:
        return 1.0
    limit = MAX_START_GAP_HOURS * 3600
    if diff_seconds >= limit:
        return 0.0
    return 1.0 - (diff_seconds - 30 * 60) / (limit - 30 * 60)


def place_similarity(left: Event, right: Event) -> float:
    """地点相似度。优先用坐标，没有坐标才退回场地名。"""
    if left.geo is not None and right.geo is not None:
        distance = haversine_km(left.geo, right.geo)
        return max(0.0, 1.0 - distance / MAX_PLACE_DISTANCE_KM)
    if left.venue_name and right.venue_name:
        return title_similarity(left.venue_name, right.venue_name)
    # 双方都没有可用的地点信息：既不能证实，也不能证伪，给中性分。
    return 0.5


def compare_events(left: Event, right: Event) -> MatchResult | None:
    """比较两条记录。硬门槛不过返回 None，否则返回相似度和依据。"""
    if left.city != right.city:
        return None

    gap_hours = abs((left.start_at - right.start_at).total_seconds()) / 3600
    if gap_hours > MAX_START_GAP_HOURS:
        return None

    reasons = [f"开始时间相差 {gap_hours:.1f} 小时"]

    if left.geo is not None and right.geo is not None:
        distance = haversine_km(left.geo, right.geo)
        if distance > MAX_PLACE_DISTANCE_KM:
            return None
        reasons.append(f"地点相距 {distance:.1f} 公里")
    elif left.venue_name and right.venue_name:
        # 没有坐标时，场地名是唯一的地点证据。名字对不上就别合并。
        venue_score = title_similarity(left.venue_name, right.venue_name)
        if venue_score < MIN_VENUE_SIMILARITY:
            return None
        reasons.append(f"场地名相似 {venue_score:.2f}")

    title_score = title_similarity(left.title, right.title)
    time_score = time_similarity(left.start_at, right.start_at)
    place_score = place_similarity(left, right)

    reasons.insert(0, f"标题相似 {title_score:.2f}")
    score = (
        TITLE_WEIGHT * title_score
        + TIME_WEIGHT * time_score
        + PLACE_WEIGHT * place_score
    )
    return MatchResult(score=score, reasons=tuple(reasons))


def find_duplicate(
    candidate: Event,
    pool: Sequence[Event],
    *,
    threshold: float = DUPLICATE_THRESHOLD,
) -> DuplicateMatch | None:
    """在候选池里找最相似的活动；没有超过阈值的就返回 None。"""
    best: DuplicateMatch | None = None
    for existing in pool:
        result = compare_events(existing, candidate)
        if result is None or result.score < threshold:
            continue
        if best is None or result.score > best.score:
            best = DuplicateMatch(
                event=existing,
                score=result.score,
                reasons=result.reasons,
            )
    return best


def merge_events(canonical: Event, incoming: Event) -> MergeOutcome:
    """把重复记录合并进规范活动。

    规则：
    - **保留原值**：两边都有值时以规范活动为准，冲突记下来供人工复核。
    - **补空**：规范活动缺的字段，用新来源的值补上。
    - **并集**：标签和来源取并集，不丢任何证据。
    """
    changes: dict[str, object] = {}
    filled: list[str] = []
    conflicts: list[str] = []

    for field_name in (
        "summary",
        "category",
        "venue_name",
        "address",
        "district",
        "geo",
        "end_at",
        "booking_url",
        "organizer",
        "image_url",
    ):
        current = getattr(canonical, field_name)
        other = getattr(incoming, field_name)
        if _is_blank(current) and not _is_blank(other):
            changes[field_name] = other
            filled.append(field_name)
        elif not _is_blank(current) and not _is_blank(other) and current != other:
            conflicts.append(field_name)

    # 价格是一组字段，要么整组保留，要么整组补上。
    if _price_unknown(canonical) and not _price_unknown(incoming):
        changes["price_min_cents"] = incoming.price_min_cents
        changes["price_max_cents"] = incoming.price_max_cents
        changes["is_free"] = incoming.is_free
        filled.append("price")
    elif not _price_unknown(canonical) and not _price_unknown(incoming):
        canonical_price = (canonical.price_min_cents, canonical.price_max_cents)
        incoming_price = (incoming.price_min_cents, incoming.price_max_cents)
        if canonical_price != incoming_price:
            conflicts.append("price")

    changes["tags"] = _union(canonical.tags, incoming.tags)
    changes["sources"] = _union_sources(canonical.sources, incoming.sources)
    changes["first_seen_at"] = _earliest(
        canonical.first_seen_at, incoming.first_seen_at
    )
    changes["last_seen_at"] = _latest(canonical.last_seen_at, incoming.last_seen_at)
    if (
        canonical.status is not EventStatus.ACTIVE
        and incoming.status is EventStatus.ACTIVE
    ):
        changes["status"] = incoming.status

    return MergeOutcome(
        event=replace(canonical, **changes),
        filled_fields=tuple(filled),
        conflicts=tuple(conflicts),
    )


def _is_blank(value: object) -> bool:
    return value is None or value == "" or value == ()


def _price_unknown(event: Event) -> bool:
    """价格未知：不是免费，也没有给出上限，下限还是默认的 0。"""
    return (
        not event.is_free
        and event.price_min_cents == 0
        and event.price_max_cents is None
    )


def _union(left: tuple[str, ...], right: tuple[str, ...]) -> tuple[str, ...]:
    """保持左边顺序，追加右边的新元素。"""
    seen = set(left)
    extra = [item for item in right if item not in seen]
    return left + tuple(extra)


def _union_sources(
    left: tuple[EventSource, ...], right: tuple[EventSource, ...]
) -> tuple[EventSource, ...]:
    seen = {(source.source_id, source.raw_record_id) for source in left}
    extra = [
        source
        for source in right
        if (source.source_id, source.raw_record_id) not in seen
    ]
    return left + tuple(extra)


def _earliest(left: datetime | None, right: datetime | None) -> datetime | None:
    values = [value for value in (left, right) if value is not None]
    return min(values) if values else None


def _latest(left: datetime | None, right: datetime | None) -> datetime | None:
    values = [value for value in (left, right) if value is not None]
    return max(values) if values else None
