"""CSV 种子数据加载器。

同一个加载器可以服务多个 CSV 来源：传入不同的 source_id 即可。
种子数据是合成的，仅用于开发和演示，不代表真实活动。
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

from app.config import PROJECT_ROOT
from app.domain.enums import EventStatus, ParseStatus
from app.domain.errors import DomainValidationError
from app.domain.geo import GeoPoint
from app.domain.models import Event, EventSource, RawRecord, compute_content_hash

SEED_SOURCE_ID = "seed-gz"
SEED_CSV_PATH = PROJECT_ROOT / "data" / "seed" / "guangzhou_events.csv"
ALT_CSV_PATH = PROJECT_ROOT / "data" / "seed" / "guangzhou_events_alt.csv"

REQUIRED_COLUMNS = {
    "event_id",
    "title",
    "start_at",
    "city",
    "price_min_yuan",
    "is_free",
    "tags",
}


@dataclass(frozen=True)
class SeedRecord:
    """一条种子数据：原始记录 + 归一化后的活动。"""

    raw: RawRecord
    event: Event


def load_seed_records(
    csv_path: Path | str | None = None,
    *,
    now: datetime | None = None,
    source_id: str = SEED_SOURCE_ID,
) -> list[SeedRecord]:
    """读取 CSV，返回原始记录与事件的配对。

    now 参数用于测试：不传时取当前 UTC 时间，作为抓取时间和首次发现时间。
    source_id 决定这批数据算哪个来源，也参与原始记录的 id 生成。
    """
    path = Path(csv_path) if csv_path is not None else SEED_CSV_PATH
    seen_at = now or datetime.now(timezone.utc)

    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        columns = set(reader.fieldnames or ())
        missing = REQUIRED_COLUMNS - columns
        if missing:
            raise ValueError(f"CSV 缺少列：{', '.join(sorted(missing))}")

        records: list[SeedRecord] = []
        for line_no, row in enumerate(reader, start=2):
            try:
                records.append(_row_to_record(row, seen_at, source_id))
            except (DomainValidationError, ValueError, KeyError) as exc:
                raise ValueError(
                    f"{path.name} 第 {line_no} 行解析失败：{exc}"
                ) from exc

    return records


def _row_to_record(
    row: dict[str, str], seen_at: datetime, source_id: str
) -> SeedRecord:
    event_id = _require(row.get("event_id"), "event_id")
    title = _require(row.get("title"), "title")
    city = _require(row.get("city"), "city")

    start_at = _parse_datetime(row.get("start_at"), "start_at")
    end_text = (row.get("end_at") or "").strip()
    end_at = _parse_datetime(end_text, "end_at") if end_text else None

    price_min_cents = _parse_yuan(row.get("price_min_yuan"), "price_min_yuan")
    max_text = (row.get("price_max_yuan") or "").strip()
    price_max_cents = (
        _parse_yuan(max_text, "price_max_yuan") if max_text else None
    )

    tags = _parse_tags(row.get("tags"))
    source_url = _optional(row.get("source_url"))

    # 原始层保留 CSV 原样，哈希用于判断“同一条内容是否已经存过”。
    # id 里带上来源，避免两个来源的内容哈希碰巧相同时互相覆盖。
    payload = dict(row)
    content_hash = compute_content_hash(payload)
    raw_record_id = f"raw-{source_id}-{content_hash[:16]}"

    raw = RawRecord(
        id=raw_record_id,
        source_id=source_id,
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
        summary=_optional(row.get("summary")) or "",
        category=_optional(row.get("category")),
        start_at=start_at,
        end_at=end_at,
        timezone=_optional(row.get("timezone")) or "Asia/Shanghai",
        venue_name=_optional(row.get("venue_name")),
        address=_optional(row.get("address")),
        city=city,
        district=_optional(row.get("district")),
        geo=_parse_geo(row),
        price_min_cents=price_min_cents,
        price_max_cents=price_max_cents,
        currency="CNY",
        is_free=_parse_bool(row.get("is_free")),
        booking_url=_optional(row.get("booking_url")),
        organizer=_optional(row.get("organizer")),
        image_url=_optional(row.get("image_url")),
        tags=tags,
        sources=(
            EventSource(
                source_id=source_id,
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

    return SeedRecord(raw=raw, event=event)


def _require(value: str | None, field: str) -> str:
    text = (value or "").strip()
    if not text:
        raise ValueError(f"{field} 不能为空")
    return text


def _optional(value: str | None) -> str | None:
    if value is None:
        return None
    text = value.strip()
    return text or None


def _parse_datetime(value: str | None, field: str) -> datetime:
    text = (value or "").strip()
    if not text:
        raise ValueError(f"{field} 不能为空")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"{field} 格式不对：{text!r}") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"{field} 必须带时区")
    return parsed


def _parse_yuan(value: str | None, field: str) -> int:
    text = (value or "").strip()
    if not text:
        raise ValueError(f"{field} 不能为空")
    try:
        amount = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"{field} 不是数字：{text!r}") from exc
    if amount < 0:
        raise ValueError(f"{field} 不能为负数")
    cents = amount * 100
    if cents != cents.to_integral_value():
        raise ValueError(f"{field} 最多两位小数")
    return int(cents)


def _parse_bool(value: str | None) -> bool:
    text = (value or "").strip().lower()
    if text in {"true", "1", "yes", "y"}:
        return True
    if text in {"false", "0", "no", "n"}:
        return False
    raise ValueError(f"is_free 不是布尔值：{value!r}")


def _parse_tags(value: str | None) -> tuple[str, ...]:
    seen: set[str] = set()
    tags: list[str] = []
    for part in (value or "").split("|"):
        tag = part.strip()
        if not tag or tag in seen:
            continue
        seen.add(tag)
        tags.append(tag)
    if not tags:
        raise ValueError("tags 不能为空")
    return tuple(tags)


def _parse_geo(row: dict[str, str]) -> GeoPoint | None:
    lat_text = (row.get("lat") or "").strip()
    lng_text = (row.get("lng") or "").strip()
    if not lat_text and not lng_text:
        return None
    if not lat_text or not lng_text:
        raise ValueError("lat 和 lng 必须同时填写")
    try:
        return GeoPoint(float(lat_text), float(lng_text))
    except ValueError as exc:
        raise ValueError(f"坐标格式不对：{lat_text!r}, {lng_text!r}") from exc
