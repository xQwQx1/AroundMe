"""补坐标：把“有场馆名但没经纬度”的活动补上坐标。

为什么需要它：秀动和市局审批表都只给场馆名/申报单位，不给街道坐标；
而搜索是按距离过滤的，没有坐标的活动根本进不了结果。
所以抓取之后要有一道“补坐标”工序。

两个约束：
1. 每次只补一小批（默认 60 条），避免一次刷新就把地图额度打完；
2. 解析结果走 geocode_text 的缓存表，同一个场馆第二次是零请求。
"""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from app.application.errors import DatabaseNotReadyError, GeocodingError
from app.application.geocoding import Geocoder, geocode_text
from app.config import CityProfile
from app.domain.errors import DomainValidationError
from app.infra.db.connection import connect
from app.infra.db.repositories.event_repo import EventRepository

DEFAULT_LIMIT = 60
PAUSE_SECONDS = 0.15


@dataclass(frozen=True)
class GeoEnrichResult:
    candidates: int
    geocoded: int
    failed: int
    unavailable: bool = False


def geocode_missing_events(
    db_path: Path | str,
    city: CityProfile,
    *,
    geocoder: Geocoder | None,
    limit: int = DEFAULT_LIMIT,
    now: datetime | None = None,
    pause_seconds: float = PAUSE_SECONDS,
) -> GeoEnrichResult:
    """给缺坐标的活动补坐标，返回本轮的处理数量。"""
    path = Path(db_path)
    if not path.exists():
        raise DatabaseNotReadyError(f"数据库不存在：{path}")

    if geocoder is None:
        return GeoEnrichResult(candidates=0, geocoded=0, failed=0, unavailable=True)

    try:
        conn = connect(path)
    except sqlite3.Error as exc:
        raise DatabaseNotReadyError(f"无法打开数据库：{path}") from exc

    geocoded = 0
    failed = 0
    try:
        try:
            rows = EventRepository(conn).list_missing_geo(city.name, limit=limit)
        except sqlite3.Error as exc:
            raise DatabaseNotReadyError("数据库尚未初始化，请先运行 init-db") from exc

        for index, row in enumerate(rows):
            text = (row["address"] or row["venue_name"] or "").strip()
            if not text:
                failed += 1
                continue

            try:
                hit = geocode_text(
                    path, city, text, geocoder=geocoder, now=now
                )
            except (GeocodingError, DomainValidationError):
                failed += 1
                continue

            # 每次只写一行、马上提交：地理编码本身会开另一个连接写缓存，
            # 长事务会把两边顶成 “database is locked”。
            with conn:
                EventRepository(conn).update_geo(
                    row["id"],
                    geo=hit.point,
                    address=hit.formatted_address,
                    district=hit.district,
                )
            geocoded += 1

            if pause_seconds and index + 1 < len(rows):
                time.sleep(pause_seconds)
    finally:
        conn.close()

    return GeoEnrichResult(
        candidates=len(rows), geocoded=geocoded, failed=failed
    )
