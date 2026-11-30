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

from app.domain.enums import EventStatus, SourceKind
from app.domain.geo import GeoPoint
from app.domain.models import (
    Event,
    EventSource,
    RawRecord,
    SourceSummary,
    TagSummary,
)
from app.domain.trust import SourceInfo, TrustAssessment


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

    def list_city_events(self, city: str) -> list[Event]:
        """读出一座城市的全部活动，还原成领域对象。

        这里只按城市粗筛，状态、距离、预算、时间留给应用层过滤。
        数据量变大后，可以把这些条件下推到 SQL，接口不用变。
        """
        rows = self.conn.execute(
            "SELECT * FROM event WHERE city = ? ORDER BY start_at, id", (city,)
        ).fetchall()
        return self._assemble(rows)

    def list_all_events(self) -> list[Event]:
        """读出全部活动。重算可信度、全库去重时用。"""
        rows = self.conn.execute(
            "SELECT * FROM event ORDER BY city, start_at, id"
        ).fetchall()
        return self._assemble(rows)

    def mark_expired(self, before_iso: str) -> int:
        """把已经结束的活动标记为 expired，返回受影响行数。

        没有 end_at 的活动按 start_at 判断：开场时间都过了，默认已结束。
        """
        cursor = self.conn.execute(
            """UPDATE event
               SET status = 'expired'
               WHERE status = 'active'
                 AND (
                     (end_at IS NOT NULL AND end_at < ?)
                     OR (end_at IS NULL AND start_at < ?)
                 )""",
            (before_iso, before_iso),
        )
        return cursor.rowcount

    def count_active(self) -> int:
        row = self.conn.execute(
            "SELECT COUNT(*) AS n FROM event WHERE status = 'active'"
        ).fetchone()
        return int(row["n"])

    def get_event(self, event_id: str) -> Event | None:
        """按 id 读一条活动，找不到返回 None。"""
        row = self.get(event_id)
        if row is None:
            return None
        return self._assemble([row])[0]

    def find_event_id_by_external(
        self, source_id: str, external_id: str
    ) -> str | None:
        """按来源外部 id 找活动 id。

        合并后的活动 id 可能与新记录不同，所以不能直接用生成的 id，
        必须回查证据链（raw_record → event_source）。
        """
        row = self.conn.execute(
            """SELECT es.event_id
               FROM event_source AS es
               JOIN raw_record AS rr ON rr.id = es.raw_record_id
               WHERE rr.source_id = ? AND rr.external_id = ?
               LIMIT 1""",
            (source_id, external_id),
        ).fetchone()
        return row["event_id"] if row is not None else None

    def list_sources(self) -> list[SourceSummary]:
        """列出所有数据源，并统计每个来源贡献了多少条活动。"""
        rows = self.conn.execute(
            """SELECT s.id, s.name, s.kind, s.reliability_prior, s.enabled,
                      COUNT(DISTINCT es.event_id) AS event_count
               FROM source AS s
               LEFT JOIN raw_record AS rr ON rr.source_id = s.id
               LEFT JOIN event_source AS es ON es.raw_record_id = rr.id
               GROUP BY s.id
               ORDER BY s.id"""
        ).fetchall()
        return [
            SourceSummary(
                id=row["id"],
                name=row["name"],
                kind=SourceKind(row["kind"]),
                reliability_prior=float(row["reliability_prior"]),
                enabled=bool(row["enabled"]),
                event_count=int(row["event_count"]),
            )
            for row in rows
        ]

    def list_tags(self) -> list[TagSummary]:
        """按使用次数从多到少列出标签，供页面做兴趣选项。"""
        rows = self.conn.execute(
            """SELECT tag, COUNT(*) AS event_count
               FROM event_tag
               GROUP BY tag
               ORDER BY event_count DESC, tag"""
        ).fetchall()
        return [
            TagSummary(tag=row["tag"], event_count=int(row["event_count"]))
            for row in rows
        ]

    def source_profiles(self) -> dict[str, SourceInfo]:
        """读出所有数据源的静态属性，供可信度打分使用。"""
        rows = self.conn.execute(
            "SELECT id, kind, reliability_prior FROM source"
        ).fetchall()
        return {
            row["id"]: SourceInfo(
                source_id=row["id"],
                kind=SourceKind(row["kind"]),
                reliability_prior=float(row["reliability_prior"]),
            )
            for row in rows
        }

    def update_geo(
        self,
        event_id: str,
        *,
        geo: GeoPoint,
        address: str | None = None,
        district: str | None = None,
    ) -> None:
        """只补坐标（以及顺手补空的地址/区县），不动其它字段。

        用 COALESCE 是为了“补空不覆盖”：抓取时已经有地址的，保持原样。
        """
        self.conn.execute(
            """UPDATE event
               SET lat = ?, lng = ?, coord_system = 'WGS84',
                   address = COALESCE(address, ?),
                   district = COALESCE(district, ?)
               WHERE id = ?""",
            (geo.lat, geo.lng, address, district, event_id),
        )

    def list_missing_geo(
        self, city: str, *, limit: int = 60
    ) -> list[sqlite3.Row]:
        """列出有场馆名/地址但没坐标的有效活动，供补坐标任务使用。"""
        return self.conn.execute(
            """SELECT id, title, address, venue_name, district
               FROM event
               WHERE city = ?
                 AND status = 'active'
                 AND lat IS NULL
                 AND lng IS NULL
                 AND (address IS NOT NULL OR venue_name IS NOT NULL)
               ORDER BY start_at, id
               LIMIT ?""",
            (city, limit),
        ).fetchall()

    def update_event(self, event: Event) -> None:
        """用领域对象整体覆盖一条活动的可写字段（不含 id 和创建时间）。"""
        if event.id is None:
            raise ValueError("更新前必须设置 event.id")
        self.conn.execute(
            """UPDATE event SET
                title = :title, summary = :summary, category = :category,
                start_at = :start_at, end_at = :end_at, timezone = :timezone,
                venue_name = :venue_name, address = :address, city = :city,
                district = :district, lat = :lat, lng = :lng,
                coord_system = :coord_system,
                price_min_cents = :price_min_cents,
                price_max_cents = :price_max_cents,
                currency = :currency, is_free = :is_free,
                booking_url = :booking_url, organizer = :organizer,
                image_url = :image_url,
                trust_score = :trust_score, trust_level = :trust_level,
                trust_reasons_json = :trust_reasons_json,
                status = :status, first_seen_at = :first_seen_at,
                last_seen_at = :last_seen_at
            WHERE id = :id""",
            _event_params(event),
        )

    def attach_evidence(
        self,
        event_id: str,
        sources: Sequence[EventSource],
        raw_records: Sequence[RawRecord],
    ) -> int:
        """把新来源的原始记录挂到一个已有活动上。

        返回真正新增的证据条数：重复挂同一条记录不会重复计数。
        """
        self._insert_raw_records(raw_records)
        added = 0
        for source in sources:
            if source.raw_record_id is None:
                raise ValueError("EventSource.raw_record_id 不能为空")
            cursor = self.conn.execute(
                """INSERT OR IGNORE INTO event_source(
                    event_id, raw_record_id, source_url,
                    match_confidence, is_primary
                ) VALUES (?, ?, ?, ?, 0)""",
                (
                    event_id,
                    source.raw_record_id,
                    source.source_url,
                    source.match_confidence,
                ),
            )
            added += cursor.rowcount
        return added

    def add_tags(self, event_id: str, tags: Sequence[str]) -> None:
        for tag in tags:
            self.conn.execute(
                """INSERT OR IGNORE INTO event_tag(event_id, tag, weight, origin)
                   VALUES (?, ?, 1.0, 'rule')""",
                (event_id, tag),
            )

    def _assemble(self, rows: Sequence[sqlite3.Row]) -> list[Event]:
        if not rows:
            return []
        event_ids = [row["id"] for row in rows]
        tags = _tags_by_event(self.conn, event_ids)
        sources = _sources_by_event(self.conn, event_ids)
        return [
            _row_to_event(row, tags.get(row["id"], ()), sources.get(row["id"], ()))
            for row in rows
        ]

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
        if event.id is None:
            raise ValueError("活动 id 不能为空")
        self.add_tags(event.id, event.tags)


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


def _placeholders(count: int) -> str:
    return ",".join("?" * count)


def _tags_by_event(
    conn: sqlite3.Connection, event_ids: Sequence[str]
) -> dict[str, tuple[str, ...]]:
    """一次查出所有活动的标签，避免每条活动查一次（N+1 查询）。"""
    rows = conn.execute(
        "SELECT event_id, tag FROM event_tag "
        f"WHERE event_id IN ({_placeholders(len(event_ids))}) "
        "ORDER BY event_id, tag",
        list(event_ids),
    ).fetchall()

    grouped: dict[str, list[str]] = {}
    for row in rows:
        grouped.setdefault(row["event_id"], []).append(row["tag"])
    return {key: tuple(value) for key, value in grouped.items()}


def _sources_by_event(
    conn: sqlite3.Connection, event_ids: Sequence[str]
) -> dict[str, tuple[EventSource, ...]]:
    """一次查出所有活动的来源证据。主来源排在前面。"""
    rows = conn.execute(
        f"""SELECT es.event_id, es.source_url, es.match_confidence,
                   rr.id AS raw_record_id, rr.external_id, rr.source_id
            FROM event_source AS es
            JOIN raw_record AS rr ON rr.id = es.raw_record_id
            WHERE es.event_id IN ({_placeholders(len(event_ids))})
            ORDER BY es.event_id, es.is_primary DESC""",
        list(event_ids),
    ).fetchall()

    grouped: dict[str, list[EventSource]] = {}
    for row in rows:
        grouped.setdefault(row["event_id"], []).append(
            EventSource(
                source_id=row["source_id"],
                external_id=row["external_id"],
                raw_record_id=row["raw_record_id"],
                source_url=row["source_url"],
                match_confidence=row["match_confidence"],
            )
        )
    return {key: tuple(value) for key, value in grouped.items()}


def _row_to_event(
    row: sqlite3.Row,
    tags: tuple[str, ...],
    sources: tuple[EventSource, ...],
) -> Event:
    """把一行 event 记录（加上标签和来源）还原成 Event。"""
    if not sources:
        # 入库时保证了至少一个来源，这里出现说明数据被破坏，直接报错。
        raise ValueError(f"活动 {row['id']} 缺少来源记录")

    lat, lng = row["lat"], row["lng"]
    geo = GeoPoint(lat, lng) if lat is not None and lng is not None else None

    return Event(
        id=row["id"],
        title=row["title"],
        summary=row["summary"],
        category=row["category"],
        start_at=_from_utc_iso(row["start_at"]),
        end_at=_from_utc_iso(row["end_at"]) if row["end_at"] else None,
        timezone=row["timezone"],
        venue_name=row["venue_name"],
        address=row["address"],
        city=row["city"],
        district=row["district"],
        geo=geo,
        price_min_cents=row["price_min_cents"],
        price_max_cents=row["price_max_cents"],
        currency=row["currency"],
        is_free=bool(row["is_free"]),
        booking_url=row["booking_url"],
        organizer=row["organizer"],
        image_url=row["image_url"],
        tags=tags,
        trust=_trust_from_row(row),
        status=EventStatus(row["status"]),
        first_seen_at=_from_utc_iso(row["first_seen_at"]),
        last_seen_at=_from_utc_iso(row["last_seen_at"]),
        sources=sources,
    )


def _trust_from_row(row: sqlite3.Row) -> TrustAssessment | None:
    if row["trust_score"] is None:
        return None
    reasons = json.loads(row["trust_reasons_json"])
    return TrustAssessment(score=int(row["trust_score"]), reasons=tuple(reasons))


def _from_utc_iso(value: str) -> datetime:
    return datetime.fromisoformat(value)
