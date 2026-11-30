"""LLM 输出的结构化模型。

这是给模型定的“合同”：
- 字段少而明确，模型不容易跑偏；
- 输出先过 Pydantic，不合法就退回规则解析，不把脏数据带进系统。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

_DOTTED_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(.*)$")


def _flexible_datetime(value: Any) -> Any:
    """把模型常见的日期写法归一成 ISO，交给 Pydantic 继续校验。

    模型会写 `2026.11.21+08:00`、`2026/11/21`、`2026年11月21日`，
    这些都不是合法 ISO 8601。这里只做格式归一，不猜日期。
    """
    if not isinstance(value, str):
        return value

    text = value.strip()
    if not text:
        return None

    text = (
        text.replace("年", "-")
        .replace("月", "-")
        .replace("日", "")
        .replace(".", "-")
        .replace("/", "-")
    )

    match = _DOTTED_DATE.match(text)
    if match is None:
        return text

    date_part = "-".join(match.groups()[:3])
    rest = match.group(4)
    if not rest:
        return f"{date_part}T00:00:00"
    if "T" not in rest and " " not in rest:
        # 只有时区偏移（+08:00）没有时刻，补一个当天零点。
        return f"{date_part}T00:00:00{rest}"
    return text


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

    @field_validator("start_at", "end_at", mode="before")
    @classmethod
    def _coerce_datetime(cls, value: Any) -> Any:
        return _flexible_datetime(value)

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


class ResearchPlan(BaseModel):
    """研究模式第一步：把需求扩展成检索词。"""

    keywords: list[str] = Field(default_factory=list, max_length=10)
    interests: list[str] = Field(default_factory=list, max_length=5)
    reason: str = Field(default="", max_length=200)


class Judgment(BaseModel):
    """研究模式第二步：对单个候选的评判。"""

    id: str = Field(min_length=1, max_length=120)
    relevance: float = Field(ge=0, le=1)
    verdict: Literal["recommend", "maybe", "skip"] = "maybe"
    reason: str = Field(default="", max_length=120)


class JudgmentBatch(BaseModel):
    judgments: list[Judgment] = Field(default_factory=list, max_length=20)


class WebLead(BaseModel):
    """从一条搜索结果里抽出来的“外部线索”。

    这不是已核实活动：时间/票价可能缺，source_index 用来回填真实链接，
    避免模型自己编 URL。
    """

    title: str = Field(min_length=1, max_length=200)
    start_at: datetime | None = None
    end_at: datetime | None = None
    venue_name: str | None = Field(default=None, max_length=200)
    address: str | None = Field(default=None, max_length=300)
    price_text: str | None = Field(default=None, max_length=100)
    summary: str = Field(default="", max_length=500)
    booking_url: str | None = Field(default=None, max_length=500)
    confidence: float = Field(default=0.5, ge=0, le=1)
    source_index: int = Field(default=0, ge=0, le=9)

    @field_validator("start_at", "end_at", mode="before")
    @classmethod
    def _coerce_datetime(cls, value: Any) -> Any:
        return _flexible_datetime(value)


class WebLeadBatch(BaseModel):
    leads: list[WebLead] = Field(default_factory=list, max_length=10)
