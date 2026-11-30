"""粘贴抽取：一段活动介绍 → 结构化活动。

只做“预览”，不直接入库。
因为抽取结果可能有错，先让人看一眼再决定要不要保存，比默默写库安全。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from app.llm.client import ChatConfig, chat_json
from app.llm.errors import LlmError
from app.llm.prompts import build_event_messages
from app.llm.schema import ExtractedEvent, ExtractResult


def extract_event_from_text(
    text: str,
    *,
    llm_config: ChatConfig,
    default_timezone: str = "Asia/Shanghai",
    now: datetime | None = None,
    client=None,
) -> ExtractResult:
    cleaned = text.strip()
    if not cleaned:
        raise ValueError("文本不能为空")

    moment = now or datetime.now(timezone.utc)
    raw = chat_json(
        llm_config,
        build_event_messages(
            cleaned, now=moment, timezone_name=default_timezone
        ),
        client=client,
    )

    title = _optional_text(raw.get("title"))
    if title is None:
        raise LlmError("LLM 没有抽取到活动名称")

    zone = ZoneInfo(default_timezone)
    start = _parse_datetime(raw.get("start_at"), "start_at")
    if start is None:
        raise LlmError("LLM 没有给出可识别的开始时间")
    if start.tzinfo is None:
        # 模型常常忘记时区，按城市时区补上，比直接报错友好。
        start = start.replace(tzinfo=zone)

    end = _parse_datetime(raw.get("end_at"), "end_at")
    if end is not None and end.tzinfo is None:
        end = end.replace(tzinfo=zone)

    price_min = _to_cents(raw.get("price_min_yuan")) or 0
    price_max = _to_cents(raw.get("price_max_yuan"))
    is_free = raw.get("is_free") is True or (
        raw.get("price_min_yuan") is not None
        and price_min == 0
        and price_max in (None, 0)
    )
    if is_free:
        price_min, price_max = 0, 0

    warnings: list[str] = []
    if start < moment - timedelta(days=1):
        # 模型偶尔会把“本周六”算到过去，这里提醒人核对，而不是默默收下。
        warnings.append("开始时间在过去，请核对年份或日期")
    if not _optional_text(raw.get("city")):
        warnings.append("没有识别到城市")
    if not _optional_text(raw.get("venue_name")) and not _optional_text(
        raw.get("address")
    ):
        warnings.append("没有识别到具体地点")
    if price_max is None and not is_free:
        warnings.append("价格不明确")

    try:
        event = ExtractedEvent(
            title=title,
            summary=_optional_text(raw.get("summary")) or "",
            start_at=start,
            end_at=end,
            venue_name=_optional_text(raw.get("venue_name")),
            address=_optional_text(raw.get("address")),
            city=_optional_text(raw.get("city")),
            price_min_cents=price_min,
            price_max_cents=price_max,
            is_free=is_free,
            tags=_tags(raw.get("tags")),
            booking_url=_optional_text(raw.get("booking_url")),
            organizer=_optional_text(raw.get("organizer")),
            confidence=_confidence(raw.get("confidence")),
        )
    except ValidationError as exc:
        raise LlmError(f"LLM 返回的活动字段不合法：{_first_error(exc)}") from exc

    return ExtractResult(event=event, warnings=tuple(warnings))


def _parse_datetime(value: Any, field: str) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise LlmError(f"{field} 不是字符串：{value!r}")

    text = value.strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise LlmError(f"{field} 时间格式无法解析：{text}") from exc


def _to_cents(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        amount = float(value)
    except (TypeError, ValueError) as exc:
        raise LlmError(f"价格无法解析：{value!r}") from exc
    if amount < 0:
        raise LlmError("价格不能为负数")
    return int(round(amount * 100))


def _optional_text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned or None


def _tags(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []

    tags: list[str] = []
    for item in value:
        tag = _optional_text(item)
        if tag and tag not in tags:
            tags.append(tag)
    return tags[:8]


def _confidence(value: Any) -> float:
    if not isinstance(value, (int, float)):
        return 0.5
    return max(0.0, min(1.0, float(value)))


def _first_error(exc: ValidationError) -> str:
    errors = exc.errors()
    return errors[0]["msg"] if errors else "未知错误"
