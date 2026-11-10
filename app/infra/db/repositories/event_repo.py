"""活动仓储。

负责把 Event 拆进 event、event_source、event_tag 三张表，
并把 RawRecord 写进 raw_record。

仓储层不负责提交事务；由调用方（应用服务）决定事务边界。
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from datetime import datetime, timezone

from app.domain.models import Event, RawRecord


class EventRepository:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def ensure_source(
        self,
        *,
        source_id: str,
        name: str,
        kind: str,
        reliability_prior: float = 0.5,
    ) -> None:
        """保证 source 表里有这个来源；已存在就跳过。"""
        self.conn.execute(
            """INSERT OR IGNORE INTO source(
                id, name, kind, reliability_prior, enabled, config_json, created_at
            ) VALUES (?, ?, ?, ?, 1, '{}', ?)""",
            (source_id, name, kind, reliability_prior, _now_iso()),
        )

    def save(self, event: Event, raw_records: Sequence[RawRecord]) -> bool:
        """保存一个活动及其原始记录。

        返回 True 表示 event 是新插入的，False 表示已存在（幂等）。
        重复调用不会重复插入关联表和标签表。
        """
        if event.id is None:
            raise ValueError("保存前必须设置 event.id")
        if not raw_records:
            raise ValueError("保存活动至少需要一条原始记录")

        self._insert_raw_records(raw_records)
        inserted = self._insert_event(event)
        self._link_sources(event)
        self._insert_tags(event)
        return inserted

    def count(self) -> int:
        row = self.conn.execute("SELECT COUNT(*) AS n FROM event").fetchone()
        return int(row["n"])

    def get(self, event_id: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM event WHERE id = ?", (event_id,)
        ).fetchone()

    def tags_for(self, event_id: str) -> list[str]:
        rows = self.conn.execute(
            "SELECT tag FROM event_tag WHERE event_id = ? ORDER BY tag",
            (event_id,),
        ).fetchall()
        return [row["tag"] for row in rows]

    def _insert_raw_records(self, raw_records: Sequence[RawRecord]) -> None:
        for raw in raw_records:
            if raw.id is None:
                raise ValueError("RawRecord.id 不能为空")

            source = self.conn.execute(
                "SELECT 1 FROM source WHERE id = ?", (raw.source_id,)
            ).fetchone()
            if source is None:
                raise ValueError(f"来源不存在：{raw.source_id}")

            self.conn.execute(
                """INSERT OR IGNORE INTO raw_record(
                    id, source_id, external_id, fetched_at, query_snapshot,
                    payload_json, content_hash, parse_status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    raw.id,
                    raw.source_id,
                    raw.external_id,
                    _to_utc_iso(raw.fetched_at),
                    None,
                    json.dumps(
                        raw.payload,
                        ensure_ascii=False,
                        sort_keys=True,
                        default=str,
                    ),
                    raw.content_hash,
                    raw.parse_status.value,
                    _to_utc_iso(raw.fetched_at),
                ),
            )

    def _insert_event(self, event: Event) -> bool:
        cursor = self.conn.execute(
            """INSERT OR IGNORE INTO event(
                id, title, summary, category, start_at, end_at, timezone,
                venue_name, address, city, district, lat, lng, coord_system,
                price_min_cents, price_max_cents, currency, is_free,
                booking_url, organizer, image_url,
                trust_score, trust_level, trust_reasons_json,
                status, first_seen_at, last_seen_at
            ) VALUES (
                :id, :title, :summary, :category, :start_at, :end_at, :timezone,
                :venue_name, :address, :city, :district, :lat, :lng, :coord_system,
                :price_min_cents, :price_max_cents, :currency, :is_free,
                :booking_url, :organizer, :image_url,
                :trust_score, :trust_level, :trust_reasons_json,
                :status, :first_seen_at, :last_seen_at
            )""",
            _event_params(event),
        )
        return cursor.rowcount == 1

    def _link_sources(self, event: Event) -> None:
        for index, source in enumerate(event.sources):
            if source.raw_record_id is None:
                raise ValueError("EventSource.raw_record_id 不能为空")
            self.conn.execute(
                """INSERT OR IGNORE INTO event_source(
                    event_id, raw_record_id, source_url,
                    match_confidence, is_primary
                ) VALUES (?, ?, ?, ?, ?)""",
                (
                    event.id,
                    source.raw_record_id,
                    source.source_url,
                    source.match_confidence,
                    1 if index == 0 else 0,
                ),
            )

    def _insert_tags(self, event: Event) -> None:
        for tag in event.tags:
            self.conn.execute(
                """INSERT OR IGNORE INTO event_tag(event_id, tag, weight, origin)
                   VALUES (?, ?, 1.0, 'rule')""",
                (event.id, tag),
            )


def _event_params(event: Event) -> dict[str, object]:
    trust = event.trust
    return {
        "id": event.id,
        "title": event.title,
        "summary": event.summary,
        "category": event.category,
        "start_at": _to_utc_iso(event.start_at),
        "end_at": _to_utc_iso(event.end_at) if event.end_at else None,
        "timezone": event.timezone,
        "venue_name": event.venue_name,
        "address": event.address,
        "city": event.city,
        "district": event.district,
        "lat": event.geo.lat if event.geo else None,
        "lng": event.geo.lng if event.geo else None,
        "coord_system": "WGS84",
        "price_min_cents": event.price_min_cents,
        "price_max_cents": event.price_max_cents,
        "currency": event.currency,
        "is_free": 1 if event.is_free else 0,
        "booking_url": event.booking_url,
        "organizer": event.organizer,
        "image_url": event.image_url,
        "trust_score": trust.score if trust else None,
        "trust_level": trust.level.value if trust else None,
        "trust_reasons_json": (
            json.dumps(list(trust.reasons), ensure_ascii=False) if trust else "[]"
        ),
        "status": event.status.value,
        "first_seen_at": (
            _to_utc_iso(event.first_seen_at) if event.first_seen_at else _now_iso()
        ),
        "last_seen_at": (
            _to_utc_iso(event.last_seen_at) if event.last_seen_at else _now_iso()
        ),
    }


def _to_utc_iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
