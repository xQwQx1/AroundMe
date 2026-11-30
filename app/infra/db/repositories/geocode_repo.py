"""地理编码缓存仓储。"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone

from app.domain.geo import GeoPoint


@dataclass(frozen=True)
class CachedLocation:
    query_text: str
    city: str
    point: GeoPoint
    formatted_address: str | None
    district: str | None
    provider: str
    created_at: datetime


class GeocodeCacheRepository:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def get(self, query_text: str, city: str) -> CachedLocation | None:
        row = self.conn.execute(
            """SELECT query_text, city, lat, lng, formatted_address,
                      district, provider, created_at
               FROM geocode_cache
               WHERE query_text = ? AND city = ?""",
            (query_text, city),
        ).fetchone()
        return _row_to_cached(row) if row is not None else None

    def put(
        self,
        query_text: str,
        city: str,
        point: GeoPoint,
        *,
        formatted_address: str | None,
        district: str | None,
        provider: str,
    ) -> None:
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self.conn.execute(
            """INSERT INTO geocode_cache(
                   query_text, city, lat, lng, formatted_address,
                   district, provider, created_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(query_text, city) DO UPDATE SET
                   lat = excluded.lat,
                   lng = excluded.lng,
                   formatted_address = excluded.formatted_address,
                   district = excluded.district,
                   provider = excluded.provider,
                   created_at = excluded.created_at""",
            (
                query_text,
                city,
                point.lat,
                point.lng,
                formatted_address,
                district,
                provider,
                now,
            ),
        )


def _row_to_cached(row: sqlite3.Row) -> CachedLocation:
    return CachedLocation(
        query_text=row["query_text"],
        city=row["city"],
        point=GeoPoint(float(row["lat"]), float(row["lng"])),
        formatted_address=row["formatted_address"],
        district=row["district"],
        provider=row["provider"],
        created_at=datetime.fromisoformat(row["created_at"]),
    )
