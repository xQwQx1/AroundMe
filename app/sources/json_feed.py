"""JSON Feed 数据源适配器。

和 CSV 的区别：JSON 自带类型，不需要“元→分”“字符串→布尔”这类解析，
但需要校验时间带时区、价格非负这些领域规则。

支持两种位置：
- 本地文件：开发和测试用，不依赖网络；
- HTTP(S) 地址：换成真实 API 时只改配置。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from app.domain.enums import EventStatus, ParseStatus
from app.domain.geo import GeoPoint
from app.domain.models import Event, EventSource, RawRecord, compute_content_hash
from app.sources.seed import SeedRecord


class JsonFeedSource:
    """一个 JSON Feed 来源。调用 fetch() 返回待入库的记录。"""

    def __init__(
        self,
        source_id: str,
        location: str | Path,
        *,
        client: httpx.Client | None = None,
        timeout: float = 10.0,
    ) -> None:
        self.source_id = source_id
        self.location = str(location)
        self.client = client
        self.timeout = timeout

    def fetch(self, *, now: datetime | None = None) -> list[SeedRecord]:
        seen_at = now or datetime.now(timezone.utc)
        payload = self._load()

        items = payload.get("events")
        if not isinstance(items, list):
            raise ValueError("JSON feed 缺少 events 数组")

        return [
            self._to_record(item, seen_at, index)
            for index, item in enumerate(items, start=1)
        ]

    def _load(self) -> dict[str, Any]:
        if self.location.startswith(("http://", "https://")):
            return self._load_remote()

        path = Path(self.location)
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise ValueError(f"读取 JSON feed 失败：{exc}") from exc
        return _parse_json(text)

    def _load_remote(self) -> dict[str, Any]:
        try:
            if self.client is not None:
                response = self.client.get(self.location)
            else:
                with httpx.Client(timeout=self.timeout) as owned_client:
                    response = owned_client.get(self.location)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise ValueError(f"抓取 JSON feed 失败：{exc}") from exc
        return _parse_json(response.text)

    def _to_record(
        self, item: Any, seen_at: datetime, index: int
    ) -> SeedRecord:
        if not isinstance(item, dict):
            raise ValueError(f"第 {index} 条活动不是对象")

        try:
            event_id = _required_text(item["id"], "id")
            title = _required_text(item["title"], "title")
            city = _required_text(item["city"], "city")
            start_at = _datetime(item["start_at"], "start_at")
            end_at = (
                _datetime(item["end_at"], "end_at") if item.get("end_at") else None
            )

            price_min = _cents(item.get("price_min_yuan", 0), "price_min_yuan")
            price_max = (
                _cents(item["price_max_yuan"], "price_max_yuan")
                if item.get("price_max_yuan") is not None
                else None
            )

            geo = None
            if item.get("lat") is not None and item.get("lng") is not None:
                geo = GeoPoint(float(item["lat"]), float(item["lng"]))

            source_url = _optional_text(item.get("source_url"))
            payload = dict(item)
            content_hash = compute_content_hash(payload)
            raw_record_id = f"raw-{self.source_id}-{content_hash[:16]}"

            raw = RawRecord(
                id=raw_record_id,
                source_id=self.source_id,
                external_id=event_id,
                fetched_at=seen_at,
                payload=payload,
                content_hash=content_hash,
                source_url=source_url,
                parse_status=ParseStatus.PARSED,
            )

            event = Event(
                id=event_id,
                title=title,
                summary=_optional_text(item.get("summary")) or "",
                category=_optional_text(item.get("category")),
                start_at=start_at,
                end_at=end_at,
                timezone=_optional_text(item.get("timezone")) or "Asia/Shanghai",
                venue_name=_optional_text(item.get("venue_name")),
                address=_optional_text(item.get("address")),
                city=city,
                district=_optional_text(item.get("district")),
                geo=geo,
                price_min_cents=price_min,
                price_max_cents=price_max,
                currency="CNY",
                is_free=bool(item.get("is_free", False)),
                booking_url=_optional_text(item.get("booking_url")),
                organizer=_optional_text(item.get("organizer")),
                image_url=_optional_text(item.get("image_url")),
                tags=_tags(item.get("tags")),
                sources=(
                    EventSource(
                        source_id=self.source_id,
                        external_id=event_id,
                        raw_record_id=raw_record_id,
                        source_url=source_url,
                        match_confidence=1.0,
                    ),
                ),
                status=EventStatus.ACTIVE,
                first_seen_at=seen_at,
                last_seen_at=seen_at,
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"第 {index} 条活动解析失败：{exc}") from exc

        return SeedRecord(raw=raw, event=event)


def _parse_json(text: str) -> dict[str, Any]:
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"JSON feed 不是合法 JSON：{exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError("JSON feed 顶层必须是对象")
    return payload


def _required_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} 不能为空")
    return value.strip()


def _optional_text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text or None


def _datetime(value: Any, field: str) -> datetime:
    if not isinstance(value, str):
        raise ValueError(f"{field} 必须是字符串")
    try:
        moment = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{field} 格式不对：{value!r}") from exc
    if moment.tzinfo is None:
        raise ValueError(f"{field} 必须带时区")
    return moment


def _cents(value: Any, field: str) -> int:
    try:
        amount = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} 必须是数字") from exc
    if amount < 0:
        raise ValueError(f"{field} 不能为负数")
    return int(round(amount * 100))


def _tags(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()

    seen: set[str] = set()
    tags: list[str] = []
    for item in value:
        if not isinstance(item, str):
            continue
        tag = item.strip()
        if tag and tag not in seen:
            seen.add(tag)
            tags.append(tag)
    return tuple(tags)
