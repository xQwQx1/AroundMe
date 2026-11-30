from __future__ import annotations

from pathlib import Path

import pytest

from app.application.errors import DatabaseNotReadyError, VenueServiceUnavailableError
from app.application.venue_service import (
    nearby_venues,
    refresh_venues,
    seed_venues,
    venue_categories,
)
from app.config import GUANGZHOU, Settings
from app.domain.geo import GeoPoint
from app.domain.venue import Venue
from app.infra.db.connection import connect
from app.infra.db.migrate import migrate
from app.infra.db.repositories.venue_repo import VenueRepository

CITY_CENTER = GeoPoint(GUANGZHOU.center_lat, GUANGZHOU.center_lng)


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "venues.db"
    migrate(path)
    return path


def test_seed_venues_is_idempotent(db_path: Path) -> None:
    first = seed_venues(db_path)
    second = seed_venues(db_path)

    assert first.fetched > 30
    assert first.inserted == first.fetched
    assert second.inserted == 0
    assert second.updated == first.fetched


def test_nearby_venues_sorted_by_distance(db_path: Path) -> None:
    seed_venues(db_path)

    hits = nearby_venues(db_path, center=CITY_CENTER, radius_km=6, limit=50)

    assert hits
    distances = [hit.distance_km for hit in hits]
    assert distances == sorted(distances)
    assert all(distance <= 6 for distance in distances)


def test_nearby_venues_filters_by_category(db_path: Path) -> None:
    seed_venues(db_path)

    hits = nearby_venues(
        db_path, center=CITY_CENTER, radius_km=20, categories=("动物园",)
    )

    assert hits
    assert all(hit.venue.category == "动物园" for hit in hits)


def test_venue_categories_returns_counts(db_path: Path) -> None:
    seed_venues(db_path)

    counts = dict(venue_categories(db_path))

    assert counts["公园"] >= 3
    assert counts["电影院"] >= 2


def test_refresh_without_map_key_is_rejected(db_path: Path) -> None:
    settings = Settings(database_path=db_path)

    with pytest.raises(VenueServiceUnavailableError):
        refresh_venues(settings, center=CITY_CENTER, radius_km=5)


def test_nearby_venues_merges_same_place_from_two_sources(db_path: Path) -> None:
    seed_venues(db_path)
    conn = connect(db_path)
    try:
        with conn:
            repo = VenueRepository(conn)
            repo.ensure_source(
                source_id="tencent-poi", name="腾讯地图场地", kind="api"
            )
            repo.upsert(
                Venue(
                    id="tencent-poi-1",
                    name="人民公园",
                    city="广州",
                    category="公园",
                    geo=GeoPoint(23.130159, 113.259013),
                    source_id="tencent-poi",
                    external_id="1",
                    address="广州市越秀区连新路2号",
                    district="越秀区",
                    tel="020-12345678",
                )
            )
    finally:
        conn.close()

    hits = nearby_venues(
        db_path, center=CITY_CENTER, radius_km=5, categories=("公园",)
    )

    same_place = [hit for hit in hits if hit.venue.name == "人民公园"]
    assert len(same_place) == 1
    # 地图那条信息更全，保留它。
    assert same_place[0].venue.source_id == "tencent-poi"


def test_nearby_venues_rejects_missing_database(tmp_path: Path) -> None:
    with pytest.raises(DatabaseNotReadyError):
        nearby_venues(
            tmp_path / "missing.db", center=CITY_CENTER, radius_km=5
        )
