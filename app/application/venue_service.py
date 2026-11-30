"""场地应用服务：写库、查附近、按关键词刷新。

读路径刻意做得和搜活动一样：
数据库只负责“取出这座城市的所有场地”，距离和类目过滤在应用层算，
这样以后要把过滤下推到 SQL，接口也不用变。
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from app.application.errors import (
    DatabaseNotReadyError,
    VenueSearchError,
    VenueServiceUnavailableError,
)
from app.config import Settings
from app.domain.geo import GeoPoint, haversine_km
from app.domain.venue import Venue
from app.infra.db.connection import connect
from app.infra.db.repositories.venue_repo import VenueRepository
from app.infra.places import place_client_from_settings
from app.sources.venues import (
    CITY,
    DEFAULT_CATEGORIES,
    SEED_CSV_PATH,
    SEED_SOURCE_ID,
    SEED_SOURCE_NAME,
    SOURCE_ID,
    SOURCE_NAME,
    TencentVenueSource,
    VenueRecord,
    load_seed_venues,
)


@dataclass(frozen=True)
class VenueHit:
    venue: Venue
    distance_km: float


@dataclass(frozen=True)
class VenueIngestResult:
    fetched: int
    inserted: int
    updated: int


def nearby_venues(
    db_path: Path | str,
    *,
    center: GeoPoint,
    radius_km: float = 5.0,
    categories: tuple[str, ...] = (),
    limit: int = 20,
    city: str = CITY,
) -> list[VenueHit]:
    """按距离升序返回范围内的场地。类目为空表示全部。"""
    path = Path(db_path)
    if not path.exists():
        raise DatabaseNotReadyError(f"数据库不存在：{path}")

    try:
        conn = connect(path)
    except sqlite3.Error as exc:
        raise DatabaseNotReadyError(f"无法打开数据库：{path}") from exc

    try:
        venues = VenueRepository(conn).list_city(city)
    except sqlite3.Error as exc:
        raise DatabaseNotReadyError("数据库尚未初始化，请先运行 init-db") from exc
    finally:
        conn.close()

    wanted = set(categories)
    best: dict[tuple[str, str], VenueHit] = {}
    for venue in venues:
        if wanted and venue.category not in wanted:
            continue
        distance = haversine_km(center, venue.geo)
        if distance > radius_km:
            continue

        hit = VenueHit(venue=venue, distance_km=distance)
        # 同一个地方可能同时来自种子和地图（名字一样、坐标差几十米）。
        # 按“名字 + 区县”合并，保留信息更全的那条；
        # 同品牌不同门店的名字本身不同（如“万达影城(北京路店)”），不会被误合并。
        key = (venue.name, venue.district or "")
        current = best.get(key)
        if current is None or _richness(venue) > _richness(current.venue):
            best[key] = hit

    hits = list(best.values())
    hits.sort(key=lambda hit: (hit.distance_km, hit.venue.name))
    return hits[:limit]


def _richness(venue: Venue) -> int:
    """字段完整度：地址、区县、电话各算一分，用于多源合并时择优。"""
    return sum(
        1 for value in (venue.address, venue.district, venue.tel) if value
    )


def ingest_venue_records(
    db_path: Path | str,
    records: list[VenueRecord],
    *,
    source_id: str,
    source_name: str,
    kind: str,
    reliability_prior: float,
    now: datetime | None = None,
) -> VenueIngestResult:
    moment = now or datetime.now(timezone.utc)
    conn = connect(db_path)
    try:
        with conn:
            repo = VenueRepository(conn)
            repo.ensure_source(
                source_id=source_id,
                name=source_name,
                kind=kind,
                reliability_prior=reliability_prior,
            )
            inserted = 0
            for record in records:
                if repo.upsert(record.venue):
                    inserted += 1
    finally:
        conn.close()

    return VenueIngestResult(
        fetched=len(records),
        inserted=inserted,
        updated=len(records) - inserted,
    )


def seed_venues(
    db_path: Path | str,
    *,
    csv_path: Path | str | None = None,
    now: datetime | None = None,
) -> VenueIngestResult:
    """把离线场地种子写进库。重复执行只会更新，不会插重复行。"""
    moment = now or datetime.now(timezone.utc)
    records = load_seed_venues(
        csv_path if csv_path is not None else SEED_CSV_PATH,
        now=moment,
        source_id=SEED_SOURCE_ID,
    )
    return ingest_venue_records(
        db_path,
        records,
        source_id=SEED_SOURCE_ID,
        source_name=SEED_SOURCE_NAME,
        kind="seed",
        reliability_prior=0.7,
        now=moment,
    )


def refresh_venues(
    settings: Settings,
    *,
    center: GeoPoint,
    radius_km: float = 5.0,
    categories: tuple[str, ...] = (),
    now: datetime | None = None,
) -> VenueIngestResult:
    """按当前位置在线抓一批场地，写进库。没有 key 时明确报错。"""
    client = place_client_from_settings(settings)
    if client is None:
        raise VenueServiceUnavailableError(
            "没有配置腾讯地图 key，无法在线搜索场地。"
            "可以先运行 python -m app.cli venues-seed 用离线种子数据。"
        )

    moment = now or datetime.now(timezone.utc)
    source = TencentVenueSource(
        client=client,
        center=center,
        radius_km=radius_km,
        categories=categories or DEFAULT_CATEGORIES,
        city=settings.city.name,
    )

    records = source.fetch(now=moment)
    if not records:
        raise VenueSearchError("地图没有返回任何场地，换个中心点或放大半径再试。")

    return ingest_venue_records(
        settings.database_path,
        records,
        source_id=SOURCE_ID,
        source_name=SOURCE_NAME,
        kind="api",
        reliability_prior=0.8,
        now=moment,
    )


def ensure_venues(
    db_path: Path | str,
    *,
    center: GeoPoint,
    radius_km: float,
    categories: tuple[str, ...],
    city: str,
    client,
) -> list[VenueHit]:
    """库里没有这个类目时，现场抓一次再查。

    Agent 推荐“美食/绿道”时经常遇到“库里还没有”；
    与其回一句“没有数据”，不如按当前位置抓一轮（一次调用，结果写库缓存）。
    """
    if client is None or not categories:
        return nearby_venues(
            db_path,
            center=center,
            radius_km=radius_km,
            categories=categories,
            city=city,
        )

    source = TencentVenueSource(
        client=client,
        center=center,
        radius_km=radius_km,
        categories=tuple(categories),
        city=city,
    )
    records = source.fetch()
    if records:
        ingest_venue_records(
            db_path,
            records,
            source_id=SOURCE_ID,
            source_name=SOURCE_NAME,
            kind="api",
            reliability_prior=0.8,
        )

    return nearby_venues(
        db_path,
        center=center,
        radius_km=radius_km,
        categories=categories,
        city=city,
    )


def venue_categories(
    db_path: Path | str, *, city: str = CITY
) -> list[tuple[str, int]]:
    path = Path(db_path)
    if not path.exists():
        raise DatabaseNotReadyError(f"数据库不存在：{path}")

    try:
        conn = connect(path)
    except sqlite3.Error as exc:
        raise DatabaseNotReadyError(f"无法打开数据库：{path}") from exc

    try:
        return VenueRepository(conn).count_by_category(city)
    except sqlite3.Error as exc:
        raise DatabaseNotReadyError("数据库尚未初始化，请先运行 init-db") from exc
    finally:
        conn.close()
