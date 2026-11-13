"""领域模型：活动、来源、查询、原始记录、画像。

设计约定：
1. 领域层只依赖标准库，不 import Web 框架或数据库。
2. 构造时校验不变量；不合格的数据直接拒绝，不把脏数据带进后面的流程。
3. 领域层不“偷偷修复”数据。去空格、转小写、去重是归一化层的职责，
   这里只做最终把关：带首尾空格的字符串、重复标签都会被拒绝。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.parse import urlparse

from app.domain.enums import BudgetLevel, EventStatus, ParseStatus, SourceKind
from app.domain.errors import DomainValidationError
from app.domain.geo import GeoPoint
from app.domain.trust import TrustAssessment


def _require_text(value: str, field: str) -> None:
    """要求字段是非空、且没有首尾空格的字符串。"""
    if not value or value != value.strip():
        raise DomainValidationError(field, "不能为空，且不能有首尾空格")


def _require_aware(value: datetime, field: str) -> None:
    """要求时间带时区。不带时区的时间无法可靠比较。"""
    if value.tzinfo is None or value.utcoffset() is None:
        raise DomainValidationError(field, "必须带时区")


def _require_http_url(value: str | None, field: str) -> None:
    """允许为空；不为空时必须是 http/https 链接。"""
    if value is None:
        return
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise DomainValidationError(field, "必须是 http 或 https 链接")


def _require_enum(value: object, enum_type: type, field: str) -> None:
    """要求值是指定枚举的实例，避免字符串悄悄混进来。"""
    if not isinstance(value, enum_type):
        raise DomainValidationError(field, f"必须是 {enum_type.__name__}")


def _require_labels(values: tuple[str, ...], field: str) -> None:
    """校验标签/兴趣列表：非空、无首尾空格、不重复。"""
    seen: set[str] = set()
    for value in values:
        _require_text(value, field)
        if value in seen:
            raise DomainValidationError(field, f"重复：{value}")
        seen.add(value)


def compute_content_hash(payload: Mapping[str, Any]) -> str:
    """把 payload 规范化后算 SHA-256，用来判断两条原始记录是否相同。

    sort_keys=True 保证字典键顺序不影响结果；
    separators 去掉多余空格，保证同一内容得到同一个哈希。
    """
    canonical = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class TimeWindow:
    """一个左闭右开的时间窗 [start, end)。"""

    start: datetime
    end: datetime

    def __post_init__(self) -> None:
        _require_aware(self.start, "start")
        _require_aware(self.end, "end")
        if self.end <= self.start:
            raise DomainValidationError("end", "必须晚于 start")

    def contains(self, moment: datetime) -> bool:
        """判断某一时刻是否落在窗口内。"""
        _require_aware(moment, "moment")
        return self.start <= moment < self.end

    def overlaps(self, start: datetime, end: datetime) -> bool:
        """判断另一个时间窗 [start, end) 是否与本窗口有交集。"""
        _require_aware(start, "start")
        _require_aware(end, "end")
        if end <= start:
            raise DomainValidationError("end", "必须晚于 start")
        return self.start < end and start < self.end


@dataclass(frozen=True, kw_only=True)
class EventSource:
    """一条活动来源证据。一个活动可以有多个来源，用于去重和可信度。"""

    source_id: str
    external_id: str | None = None
    raw_record_id: str | None = None
    source_url: str | None = None
    match_confidence: float = 1.0

    def __post_init__(self) -> None:
        _require_text(self.source_id, "source_id")
        if self.external_id is not None:
            _require_text(self.external_id, "external_id")
        if self.raw_record_id is not None:
            _require_text(self.raw_record_id, "raw_record_id")
        _require_http_url(self.source_url, "source_url")
        if not 0 <= self.match_confidence <= 1:
            raise DomainValidationError("match_confidence", "必须在 0 到 1 之间")


@dataclass(frozen=True, kw_only=True)
class Event:
    """一个归一化后的活动。

    必填字段放在前面；其余字段有默认值。
    使用 kw_only=True 后必须写参数名，避免长参数列表传错位置。
    """

    title: str
    start_at: datetime
    city: str
    sources: tuple[EventSource, ...]

    id: str | None = None
    summary: str = ""
    category: str | None = None
    end_at: datetime | None = None
    timezone: str = "Asia/Shanghai"
    venue_name: str | None = None
    address: str | None = None
    district: str | None = None
    geo: GeoPoint | None = None
    price_min_cents: int = 0
    price_max_cents: int | None = None
    currency: str = "CNY"
    is_free: bool = False
    booking_url: str | None = None
    organizer: str | None = None
    image_url: str | None = None
    tags: tuple[str, ...] = ()
    trust: TrustAssessment | None = None
    status: EventStatus = EventStatus.ACTIVE
    first_seen_at: datetime | None = None
    last_seen_at: datetime | None = None

    def __post_init__(self) -> None:
        _require_text(self.title, "title")
        _require_text(self.city, "city")
        _require_text(self.timezone, "timezone")
        _require_aware(self.start_at, "start_at")

        if self.id is not None:
            _require_text(self.id, "id")
        if self.end_at is not None:
            _require_aware(self.end_at, "end_at")
            if self.end_at < self.start_at:
                raise DomainValidationError("end_at", "不能早于 start_at")

        if not self.sources:
            raise DomainValidationError("sources", "活动至少需要一个来源")
        for source in self.sources:
            if not isinstance(source, EventSource):
                raise DomainValidationError("sources", "必须是 EventSource 元组")

        for field_name in ("category", "venue_name", "address", "district", "organizer"):
            value = getattr(self, field_name)
            if value is not None:
                _require_text(value, field_name)
        if self.summary:
            _require_text(self.summary, "summary")

        if self.geo is not None and not isinstance(self.geo, GeoPoint):
            raise DomainValidationError("geo", "必须是 GeoPoint")

        if self.price_min_cents < 0:
            raise DomainValidationError("price_min_cents", "不能为负数")
        if self.price_max_cents is not None:
            if self.price_max_cents < self.price_min_cents:
                raise DomainValidationError(
                    "price_max_cents", "不能小于 price_min_cents"
                )
        if self.is_free and (
            self.price_min_cents != 0 or self.price_max_cents not in (None, 0)
        ):
            raise DomainValidationError("is_free", "免费活动的价格必须为 0")

        if (
            len(self.currency) != 3
            or not self.currency.isalpha()
            or self.currency != self.currency.upper()
        ):
            raise DomainValidationError("currency", "必须是三个大写字母，如 CNY")

        _require_labels(self.tags, "tags")
        _require_enum(self.status, EventStatus, "status")
        if self.trust is not None and not isinstance(self.trust, TrustAssessment):
            raise DomainValidationError("trust", "必须是 TrustAssessment")

        _require_http_url(self.booking_url, "booking_url")
        _require_http_url(self.image_url, "image_url")

        for field_name in ("first_seen_at", "last_seen_at"):
            value = getattr(self, field_name)
            if value is not None:
                _require_aware(value, field_name)

    def is_active_at(self, moment: datetime) -> bool:
        """判断活动在某一时刻是否正在进行。"""
        _require_aware(moment, "moment")
        if self.status is not EventStatus.ACTIVE:
            return False
        if moment < self.start_at:
            return False
        return self.end_at is None or moment <= self.end_at

    def overlaps(self, window: TimeWindow) -> bool:
        """判断活动是否与给定时间窗有交集。

        没有结束时间的活动按“瞬时”处理：
        只要开始时间落在窗口内就算匹配。
        """
        if not isinstance(window, TimeWindow):
            raise DomainValidationError("window", "必须是 TimeWindow")
        end = self.end_at if self.end_at is not None else self.start_at
        return window.start <= end and self.start_at < window.end


@dataclass(frozen=True, kw_only=True)
class UserQuery:
    """一次搜索请求。API 层负责把用户输入转换成它。"""

    center: GeoPoint
    city: str
    radius_km: float = 5.0
    interests: tuple[str, ...] = ()
    budget_max_cents: int | None = None
    time_window: TimeWindow | None = None
    limit: int = 20

    def __post_init__(self) -> None:
        if not isinstance(self.center, GeoPoint):
            raise DomainValidationError("center", "必须是 GeoPoint")
        _require_text(self.city, "city")
        if not 0.5 <= self.radius_km <= 50:
            raise DomainValidationError("radius_km", "必须在 0.5 到 50 公里之间")
        _require_labels(self.interests, "interests")
        if self.budget_max_cents is not None and self.budget_max_cents < 0:
            raise DomainValidationError("budget_max_cents", "不能为负数")
        if self.time_window is not None and not isinstance(
            self.time_window, TimeWindow
        ):
            raise DomainValidationError("time_window", "必须是 TimeWindow")
        if not 1 <= self.limit <= 100:
            raise DomainValidationError("limit", "必须在 1 到 100 之间")


@dataclass(frozen=True, kw_only=True)
class UserProfile:
    """用户画像。兴趣用 (标签, 权重) 元组表示，权重 0-1。"""

    id: str
    home: GeoPoint | None = None
    interests: tuple[tuple[str, float], ...] = ()
    budget_level: BudgetLevel = BudgetLevel.MEDIUM
    default_radius_km: float = 5.0

    def __post_init__(self) -> None:
        _require_text(self.id, "id")
        if self.home is not None and not isinstance(self.home, GeoPoint):
            raise DomainValidationError("home", "必须是 GeoPoint")

        seen: set[str] = set()
        for name, weight in self.interests:
            _require_text(name, "interests")
            if name in seen:
                raise DomainValidationError("interests", f"兴趣重复：{name}")
            seen.add(name)
            if not 0 <= weight <= 1:
                raise DomainValidationError(
                    "interests", f"{name} 的权重必须在 0 到 1 之间"
                )

        _require_enum(self.budget_level, BudgetLevel, "budget_level")
        if not 0.5 <= self.default_radius_km <= 50:
            raise DomainValidationError(
                "default_radius_km", "必须在 0.5 到 50 公里之间"
            )

    @property
    def interest_weights(self) -> dict[str, float]:
        return dict(self.interests)


@dataclass(frozen=True, kw_only=True)
class RawRecord:
    """一条未经清洗的原始记录。它不可变，保留抓取时的原样。"""

    source_id: str
    fetched_at: datetime
    payload: dict[str, Any]
    content_hash: str
    id: str | None = None
    external_id: str | None = None
    source_url: str | None = None
    parse_status: ParseStatus = ParseStatus.PENDING

    def __post_init__(self) -> None:
        _require_text(self.source_id, "source_id")
        _require_aware(self.fetched_at, "fetched_at")
        if not isinstance(self.payload, dict):
            raise DomainValidationError("payload", "必须是字典")
        _require_text(self.content_hash, "content_hash")
        if self.id is not None:
            _require_text(self.id, "id")
        if self.external_id is not None:
            _require_text(self.external_id, "external_id")
        _require_http_url(self.source_url, "source_url")
        _require_enum(self.parse_status, ParseStatus, "parse_status")


@dataclass(frozen=True)
class SourceSummary:
    """一个数据源及它的统计信息，用于展示“数据从哪来”。"""

    id: str
    name: str
    kind: SourceKind
    reliability_prior: float
    enabled: bool
    event_count: int

    def __post_init__(self) -> None:
        _require_text(self.id, "id")
        _require_text(self.name, "name")
        _require_enum(self.kind, SourceKind, "kind")
        if not 0 <= self.reliability_prior <= 1:
            raise DomainValidationError(
                "reliability_prior", "必须在 0 到 1 之间"
            )
        if self.event_count < 0:
            raise DomainValidationError("event_count", "不能为负数")


@dataclass(frozen=True)
class TagSummary:
    """一个标签及用过它的活动数量。"""

    tag: str
    event_count: int

    def __post_init__(self) -> None:
        _require_text(self.tag, "tag")
        if self.event_count < 0:
            raise DomainValidationError("event_count", "不能为负数")
