"""场地仓储。

一张表就够了：场地没有来源合并、没有可信度打分，也没有多来源证据链。
唯一要小心的是“重复刷新不能插重复行”，所以用 id 作为冲突键做 upsert。
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

from app.domain.geo import GeoPoint
from app.domain.venue import Venue


class VenueRepository:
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
        self.conn.execute(
            """INSERT OR IGNORE INTO source(
                id, name, kind, reliability_prior, enabled, config_json, created_at
            ) VALUES (?, ?, ?, ?, 1, '{}', ?)""",
            (source_id, name, kind, reliability_prior, _now_iso()),
        )

    def upsert(self, venue: Venue) -> bool:
        """插入或更新一条场地，返回 True 表示新插入。

        冲突键用主键 id：external_id 可能为空，靠 (source_id, external_id)
        唯一约束挡不住 NULL 造成的重复。
        """
        existed = (
            self.conn.execute(
                "SELECT 1 FROM venue WHERE id = ?", (venue.id,)
            ).fetchone()
            is not None
        )

        self.conn.execute(
            """INSERT INTO venue(
                id, name, city, category, lat, lng, coord_system,
                address, district, tel, source_id, external_id, source_url,
                is_free, tags_json, first_seen_at, last_seen_at
            ) VALUES (
                :id, :name, :city, :category, :lat, :lng, 'WGS84',
                :address, :district, :tel, :source_id, :external_id, :source_url,
                :is_free, :tags_json, :first_seen_at, :last_seen_at
            )
            ON CONFLICT(id) DO UPDATE SET
                name = excluded.name,
                city = excluded.city,
                category = excluded.category,
                lat = excluded.lat,
                lng = excluded.lng,
                address = excluded.address,
                district = excluded.district,
                tel = excluded.tel,
                source_url = excluded.source_url,
                is_free = excluded.is_free,
                tags_json = excluded.tags_json,
                last_seen_at = excluded.last_seen_at""",
            _venue_params(venue),
        )
        return not existed

    def list_city(self, city: str) -> list[Venue]:
        rows = self.conn.execute(
            "SELECT * FROM venue WHERE city = ? ORDER BY category, name", (city,)
        ).fetchall()
        return [_row_to_venue(row) for row in rows]

    def count(self) -> int:
        row = self.conn.execute("SELECT COUNT(*) AS n FROM venue").fetchone()
        return int(row["n"])

    def count_by_category(self, city: str) -> list[tuple[str, int]]:
        rows = self.conn.execute(
            """SELECT category, COUNT(*) AS n
               FROM venue WHERE city = ?
               GROUP BY category ORDER BY n DESC, category""",
            (city,),
        ).fetchall()
        return [(row["category"], int(row["n"])) for row in rows]


def _venue_params(venue: Venue) -> dict[str, object]:
    first_seen = venue.first_seen_at or datetime.now(timezone.utc)
    last_seen = venue.last_seen_at or first_seen
    return {
        "id": venue.id,
        "name": venue.name,
        "city": venue.city,
        "category": venue.category,
        "lat": venue.geo.lat,
        "lng": venue.geo.lng,
        "address": venue.address,
        "district": venue.district,
        "tel": venue.tel,
        "source_id": venue.source_id,
        "external_id": venue.external_id,
        "source_url": venue.source_url,
        "is_free": None if venue.is_free is None else int(venue.is_free),
        "tags_json": json.dumps(list(venue.tags), ensure_ascii=False),
        "first_seen_at": _to_utc_iso(first_seen),
        "last_seen_at": _to_utc_iso(last_seen),
    }


def _row_to_venue(row: sqlite3.Row) -> Venue:
    is_free = row["is_free"]
    return Venue(
        id=row["id"],
        name=row["name"],
        city=row["city"],
        category=row["category"],
        geo=GeoPoint(row["lat"], row["lng"]),
        source_id=row["source_id"],
        external_id=row["external_id"],
        address=row["address"],
        district=row["district"],
        tel=row["tel"],
        source_url=row["source_url"],
        is_free=None if is_free is None else bool(is_free),
        tags=tuple(json.loads(row["tags_json"] or "[]")),
        first_seen_at=datetime.fromisoformat(row["first_seen_at"]),
        last_seen_at=datetime.fromisoformat(row["last_seen_at"]),
    )


def _to_utc_iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


