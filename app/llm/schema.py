"""LLM 输出的结构化模型。

这是给模型定的“合同”：
- 字段少而明确，模型不容易跑偏；
- 输出先过 Pydantic，不合法就退回规则解析，不把脏数据带进系统。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from pydantic import BaseModel, Field, model_validator


class ParsedQuery(BaseModel):
    """从一句话里解析出的搜索条件。没提到的字段是 None。"""

    interests: list[str] = Field(default_factory=list, max_length=5)
    radius_km: float | None = Field(default=None, ge=0.5, le=50)
    budget_max_yuan: float | None = Field(default=None, ge=0)
    days: int | None = Field(default=None, ge=1, le=365)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)

    def is_empty(self) -> bool:
        return not self.interests and all(
            value is None
            for value in (
                self.radius_km,
                self.budget_max_yuan,
                self.days,
                self.lat,
                self.lng,
            )
        )


@dataclass(frozen=True)
class ParseResult:
    """一次解析的结果，以及它是谁解析的。"""

    source: str  # "llm" | "rules"
    query: ParsedQuery
    warnings: tuple[str, ...] = ()


class ExtractedEvent(BaseModel):
    """从一段活动文本里抽取出的活动。"""

    title: str = Field(min_length=1, max_length=200)
    summary: str = ""
    start_at: datetime
    end_at: datetime | None = None
    venue_name: str | None = None
    address: str | None = None
    city: str | None = None
    price_min_cents: int = Field(default=0, ge=0)
    price_max_cents: int | None = None
    is_free: bool = False
    tags: list[str] = Field(default_factory=list, max_length=8)
    booking_url: str | None = None
    organizer: str | None = None
    confidence: float = Field(default=0.5, ge=0, le=1)

    @model_validator(mode="after")
    def _check_times(self) -> ExtractedEvent:
        if self.start_at.tzinfo is None or self.start_at.utcoffset() is None:
            raise ValueError("start_at 必须带时区")
        if self.end_at is not None:
            if self.end_at.tzinfo is None or self.end_at.utcoffset() is None:
                raise ValueError("end_at 必须带时区")
            if self.end_at < self.start_at:
                raise ValueError("end_at 不能早于 start_at")
        return self

    @model_validator(mode="after")
    def _check_price(self) -> ExtractedEvent:
        if (
            self.price_max_cents is not None
            and self.price_max_cents < self.price_min_cents
        ):
            raise ValueError("price_max_cents 不能小于 price_min_cents")
        if self.is_free and (
            self.price_min_cents != 0 or self.price_max_cents not in (None, 0)
        ):
            raise ValueError("免费活动的价格必须为 0")
        return self


@dataclass(frozen=True)
class ExtractResult:
    event: ExtractedEvent
    warnings: tuple[str, ...] = ()
