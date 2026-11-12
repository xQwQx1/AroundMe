"""可信度：分数到等级的映射、评估结果对象，以及打分公式。

可信度评估的是**证据强度**，不是事实正确：
系统没法证明活动一定举办，只能说明有多少独立证据支持它。

分工：
- 这个文件只做纯计算，不读数据库、不读配置；
- 来源可靠性和城市边界由调用方传进来，方便测试和换城市。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from app.domain.enums import SourceKind, TrustLevel
from app.domain.errors import DomainValidationError

if TYPE_CHECKING:
    # 只为类型标注导入；运行时不导入，避免和 models.py 循环依赖。
    from app.domain.models import Event


def trust_level_from_score(score: int) -> TrustLevel:
    """把 0-100 的分数映射成 A/B/C/D 等级。

    边界取“下包含”：80 分是 A，79 分是 B；60 分是 B，59 是 C。
    """
    if not 0 <= score <= 100:
        raise DomainValidationError("trust_score", "可信度分数必须在 0 到 100 之间")
    if score >= 80:
        return TrustLevel.A
    if score >= 60:
        return TrustLevel.B
    if score >= 40:
        return TrustLevel.C
    return TrustLevel.D


@dataclass(frozen=True)
class TrustAssessment:
    """一次可信度评估的结果。

    等级不单独存，永远由分数推导，避免分数和等级对不上。
    """

    score: int
    reasons: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        trust_level_from_score(self.score)
        for reason in self.reasons:
            if not reason.strip():
                raise DomainValidationError("trust_reasons", "理由不能为空")

    @property
    def level(self) -> TrustLevel:
        return trust_level_from_score(self.score)


@dataclass(frozen=True)
class SourceInfo:
    """一个数据源的静态属性。来自 source 表，由仓储层读出来。"""

    source_id: str
    kind: SourceKind
    reliability_prior: float

    def __post_init__(self) -> None:
        if not self.source_id or self.source_id != self.source_id.strip():
            raise DomainValidationError("source_id", "不能为空，且不能有首尾空格")
        if not isinstance(self.kind, SourceKind):
            raise DomainValidationError("kind", "必须是 SourceKind")
        if not 0 <= self.reliability_prior <= 1:
            raise DomainValidationError(
                "reliability_prior", "必须在 0 到 1 之间"
            )


# 六个信号的总权重是 95；用户反馈（5 分）留到后面阶段再启用。
# 计算时按“实际参与的信号权重”归一化，所以少一个信号不会把总分整体压低。
TRUST_SIGNAL_WEIGHTS: dict[str, float] = {
    "authority": 25.0,
    "completeness": 15.0,
    "corroboration": 20.0,
    "timeliness": 15.0,
    "consistency": 10.0,
    "extraction": 10.0,
}

# 结构化数据的抽取置信度高，网页抓取的最低。
KIND_CONFIDENCE: dict[SourceKind, float] = {
    SourceKind.SEED: 1.0,
    SourceKind.API: 0.95,
    SourceKind.MANUAL: 0.8,
    SourceKind.RSS: 0.65,
    SourceKind.HTML: 0.55,
}

UNKNOWN_SOURCE_CONFIDENCE = 0.5
UNKNOWN_SOURCE_AUTHORITY = 0.3
MAX_PRICE_CENTS = 500_000  # 5000 元，超过就当价格可疑


def assess_trust(
    event: Event,
    sources: Mapping[str, SourceInfo],
    *,
    now: datetime,
    city_bbox: tuple[float, float, float, float] | None = None,
) -> TrustAssessment:
    """按六个信号给活动打 0-100 分，并给出每条理由。

    now 由调用方传入，保证同一份数据在任何时刻都能复现同一结果。
    """
    if now.tzinfo is None or now.utcoffset() is None:
        raise DomainValidationError("now", "必须带时区")

    profiles = [
        sources[source.source_id]
        for source in event.sources
        if source.source_id in sources
    ]
    reasons: list[str] = []
    scores: dict[str, float] = {}

    # 1. 来源权威性：取所有来源里最高的那个，一个可靠来源就够。
    if profiles:
        best = max(profiles, key=lambda item: item.reliability_prior)
        scores["authority"] = best.reliability_prior
        reasons.append(f"来源权威性 {best.reliability_prior:.2f}（{best.source_id}）")
    else:
        scores["authority"] = UNKNOWN_SOURCE_AUTHORITY
        reasons.append("来源未知，按最低权威性计")

    # 2. 字段完整度：必填字段填了多少。
    present, total = _completeness(event)
    scores["completeness"] = present / total
    reasons.append(f"字段完整度 {present}/{total}")

    # 3. 跨源印证：独立来源越多越可信。
    distinct_sources = len({source.source_id for source in event.sources})
    scores["corroboration"] = _corroboration(distinct_sources)
    reasons.append(f"跨源印证 {distinct_sources} 个独立来源")

    # 4. 时效性：活动越近、信息越新越好。
    timeliness, note = _timeliness(event, now)
    scores["timeliness"] = timeliness
    reasons.append(f"时效性：{note}")

    # 5. 内部一致性：几条常识性检查。
    passed, checks, failed = _consistency(event, now, city_bbox)
    scores["consistency"] = passed / checks
    detail = f"一致性 {passed}/{checks} 项通过"
    if failed:
        detail += f"（未通过：{'、'.join(failed)}）"
    reasons.append(detail)

    # 6. 抽取置信度：数据来源越结构化越高。
    if profiles:
        best_kind = max(profiles, key=lambda item: KIND_CONFIDENCE[item.kind]).kind
        scores["extraction"] = KIND_CONFIDENCE[best_kind]
        reasons.append(f"抽取置信度：{best_kind.value}")
    else:
        scores["extraction"] = UNKNOWN_SOURCE_CONFIDENCE
        reasons.append("抽取置信度：未知来源")

    total_weight = sum(TRUST_SIGNAL_WEIGHTS[name] for name in scores)
    weighted = sum(
        TRUST_SIGNAL_WEIGHTS[name] * value for name, value in scores.items()
    )
    score = round(weighted / total_weight * 100)
    return TrustAssessment(score=max(0, min(100, score)), reasons=tuple(reasons))


def _completeness(event: Event) -> tuple[int, int]:
    checks = (
        bool(event.summary),
        bool(event.venue_name),
        bool(event.address),
        event.geo is not None,
        event.is_free or event.price_max_cents is not None,
        bool(event.booking_url),
        bool(event.organizer),
        bool(event.image_url),
    )
    return sum(checks), len(checks)


def _corroboration(source_count: int) -> float:
    """一个来源不算失败，只算“尚未印证”，拿不到高分。

    这样单个来源最多只能到 B 级；跨源印证之后才可能升到 A。
    """
    if source_count >= 3:
        return 1.0
    if source_count == 2:
        return 0.7
    return 0.3


def _timeliness(event: Event, now: datetime) -> tuple[float, str]:
    if event.end_at is not None and event.end_at < now:
        return 0.1, "活动已结束"

    if event.start_at < now:
        score, note = 0.5, "活动已开始"
    else:
        days = (event.start_at - now).total_seconds() / 86400
        if days <= 1:
            score, note = 1.0, "24 小时内开始"
        elif days <= 7:
            score, note = 0.9, "一周内开始"
        elif days <= 30:
            score, note = 0.75, "一个月内开始"
        else:
            score, note = 0.5, "一个月以后开始"

    if event.last_seen_at is not None and now - event.last_seen_at > timedelta(days=14):
        score *= 0.7
        note += "，信息已超过 14 天未更新"
    return score, note


def _consistency(
    event: Event,
    now: datetime,
    city_bbox: tuple[float, float, float, float] | None,
) -> tuple[int, int, list[str]]:
    failed: list[str] = []
    passed = 0

    if event.geo is not None and (
        city_bbox is None or _inside_bbox(city_bbox, event.geo.lat, event.geo.lng)
    ):
        passed += 1
    else:
        failed.append("坐标缺失或越界")

    if event.end_at is None or event.end_at - event.start_at <= timedelta(days=30):
        passed += 1
    else:
        failed.append("活动时长超过 30 天")

    if event.price_max_cents is None or event.price_max_cents <= MAX_PRICE_CENTS:
        passed += 1
    else:
        failed.append("价格上限异常")

    if now - timedelta(days=1) <= event.start_at <= now + timedelta(days=730):
        passed += 1
    else:
        failed.append("开始时间超出合理范围")

    return passed, 4, failed


def _inside_bbox(
    bbox: tuple[float, float, float, float], lat: float, lng: float
) -> bool:
    min_lat, min_lng, max_lat, max_lng = bbox
    return min_lat <= lat <= max_lat and min_lng <= lng <= max_lng
