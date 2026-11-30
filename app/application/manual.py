"""手动导入：把一条“已经结构化”的活动写进库。

用途：商业演出（大麦、大剧院、花城满座等）没有稳定公开接口，
用户复制文案或链接后由 LLM 抽取，确认无误再走这里入库。

复用既有的导入链路（去重合并、来源证据、可信度打分），
所以手动导入和自动抓取在数据模型上完全平等。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from app.application.errors import GeocodingError
from app.application.geocoding import Geocoder, geocode_text
from app.application.ingest import IngestResult, ingest_records
from app.config import CityProfile
from app.domain.enums import EventStatus, ParseStatus
from app.domain.geo import GeoPoint
from app.domain.models import Event, EventSource, RawRecord, compute_content_hash
from app.infra.db.connection import connect
from app.infra.db.repositories.event_repo import EventRepository
from app.sources.seed import SeedRecord

MANUAL_SOURCE_ID = "manual-import"
MANUAL_SOURCE_NAME = "手动导入"
MANUAL_RELIABILITY = 0.5


@dataclass(frozen=True)
class ManualEventInput:
    title: str
    start_at: datetime
    end_at: datetime | None = None
    summary: str = ""
    venue_name: str | None = None
    address: str | None = None
    city: str | None = None
    price_min_cents: int = 0
    price_max_cents: int | None = None
    is_free: bool = False
    tags: tuple[str, ...] = ()
    booking_url: str | None = None
    organizer: str | None = None
    source_url: str | None = None
    location_text: str | None = None


@dataclass(frozen=True)
class SaveResult:
    event_id: str
    created: bool
    merged: bool
    geocoded: bool
    filled_fields: int
    conflicts: int


def save_manual_event(
    db_path: Path | str,
    city: CityProfile,
    data: ManualEventInput,
    *,
    geocoder: Geocoder | None = None,
    now: datetime | None = None,
) -> SaveResult:
    moment = now or datetime.now(timezone.utc)
    zone = ZoneInfo(city.timezone)

    start_at = _aware(data.start_at, zone)
    end_at = _aware(data.end_at, zone) if data.end_at is not None else None
    if end_at is not None and end_at < start_at:
        raise ValueError("结束时间不能早于开始时间")

    geo, geocoded = _resolve_geo(db_path, city, data, geocoder, moment)
    payload = _payload(data, start_at, end_at)
    content_hash = compute_content_hash(payload)
    external_id = f"manual-{content_hash[:16]}"
    raw_record_id = f"raw-{MANUAL_SOURCE_ID}-{content_hash[:16]}"

    raw = RawRecord(
        id=raw_record_id,
        source_id=MANUAL_SOURCE_ID,
        external_id=external_id,
        fetched_at=moment,
        payload=payload,
        content_hash=content_hash,
        source_url=data.source_url,
        parse_status=ParseStatus.PARSED,
    )

    event = Event(
        id=external_id,
        title=data.title,
        summary=data.summary,
        start_at=start_at,
        end_at=end_at,
        timezone=city.timezone,
        venue_name=data.venue_name,
        address=data.address,
        city=data.city or city.name,
        geo=geo,
        price_min_cents=data.price_min_cents,
        price_max_cents=data.price_max_cents,
        currency="CNY",
        is_free=data.is_free,
        booking_url=data.booking_url,
        organizer=data.organizer,
        tags=data.tags,
        sources=(
            EventSource(
                source_id=MANUAL_SOURCE_ID,
                external_id=external_id,
                raw_record_id=raw_record_id,
                source_url=data.source_url,
                match_confidence=1.0,
            ),
        ),
        status=EventStatus.ACTIVE,
        first_seen_at=moment,
        last_seen_at=moment,
    )

    result: IngestResult = ingest_records(
        db_path,
        [SeedRecord(raw=raw, event=event)],
        source_id=MANUAL_SOURCE_ID,
        source_name=MANUAL_SOURCE_NAME,
        kind="manual",
        reliability_prior=MANUAL_RELIABILITY,
        now=moment,
        city_bbox=city.bbox,
    )

    return SaveResult(
        event_id=_lookup_event_id(db_path, external_id) or event.id,
        created=result.accepted == 1,
        merged=result.merged == 1,
        geocoded=geocoded,
        filled_fields=result.filled,
        conflicts=result.conflicts,
    )


def _resolve_geo(
    db_path: Path | str,
    city: CityProfile,
    data: ManualEventInput,
    geocoder: Geocoder | None,
    moment: datetime,
) -> tuple[GeoPoint | None, bool]:
    """尽量把场馆/地址转成坐标；失败不影响入库，只是不参与距离搜索。"""
    if geocoder is None:
        return None, False

    text = data.location_text or data.address or data.venue_name
    if not text:
        return None, False

    try:
        hit = geocode_text(
            db_path, city, text, geocoder=geocoder, now=moment
        )
    except GeocodingError:
        return None, False

    return hit.point, True


def _lookup_event_id(db_path: Path | str, external_id: str) -> str | None:
    conn = connect(db_path)
    try:
        return EventRepository(conn).find_event_id_by_external(
            MANUAL_SOURCE_ID, external_id
        )
    finally:
        conn.close()


def _payload(
    data: ManualEventInput, start_at: datetime, end_at: datetime | None
) -> dict[str, object]:
    return {
        "title": data.title,
        "start_at": start_at.isoformat(),
        "end_at": end_at.isoformat() if end_at is not None else None,
        "venue_name": data.venue_name,
        "address": data.address,
        "city": data.city,
        "price_min_cents": data.price_min_cents,
        "price_max_cents": data.price_max_cents,
        "is_free": data.is_free,
        "tags": list(data.tags),
        "booking_url": data.booking_url,
        "organizer": data.organizer,
        "source_url": data.source_url,
        "location_text": data.location_text,
    }


def _aware(value: datetime, zone: ZoneInfo) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=zone)
    return value


__all__ = [
    "MANUAL_SOURCE_ID",
    "MANUAL_SOURCE_NAME",
    "ManualEventInput",
    "SaveResult",
    "save_manual_event",
]
