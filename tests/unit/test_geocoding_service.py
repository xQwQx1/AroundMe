from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.application.errors import (
    GeocodingUnavailableError,
    LocationNotFoundError,
)
from app.application.geocoding import GeocodeHit, geocode_text
from app.config import GUANGZHOU
from app.domain.errors import DomainValidationError
from app.domain.geo import GeoPoint
from app.infra.db.migrate import migrate

NOW = datetime(2026, 11, 12, 6, 0, tzinfo=timezone.utc)


class FakeGeocoder:
    provider = "fake"

    def __init__(self, point: GeoPoint) -> None:
        self.point = point
        self.calls: list[tuple[str, str | None]] = []

    def geocode(self, text: str, *, city: str | None = None) -> GeocodeHit:
        self.calls.append((text, city))
        return GeocodeHit(
            point=self.point,
            formatted_address=f"{text}附近",
            district="天河区",
        )


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "geocode.db"
    migrate(path)
    return path


def test_first_call_hits_provider_then_cache(db_path: Path) -> None:
    geocoder = FakeGeocoder(GeoPoint(23.1065, 113.3245))

    first = geocode_text(db_path, GUANGZHOU, "珠江新城", geocoder=geocoder, now=NOW)
    second = geocode_text(db_path, GUANGZHOU, "珠江新城", geocoder=geocoder, now=NOW)

    assert first.source == "provider"
    assert first.provider == "fake"
    assert second.source == "cache"
    assert second.point == first.point
    assert len(geocoder.calls) == 1
    assert geocoder.calls[0] == ("珠江新城", "广州")


def test_text_whitespace_is_normalized(db_path: Path) -> None:
    geocoder = FakeGeocoder(GeoPoint(23.1065, 113.3245))

    result = geocode_text(
        db_path, GUANGZHOU, "  珠江   新城 ", geocoder=geocoder, now=NOW
    )

    assert result.query == "珠江 新城"
    assert geocoder.calls[0][0] == "珠江 新城"


def test_without_geocoder_reports_unavailable(db_path: Path) -> None:
    with pytest.raises(GeocodingUnavailableError, match="TENCENT"):
        geocode_text(db_path, GUANGZHOU, "珠江新城", geocoder=None, now=NOW)


def test_result_outside_city_is_rejected(db_path: Path) -> None:
    geocoder = FakeGeocoder(GeoPoint(39.9087, 116.3975))  # 北京

    with pytest.raises(LocationNotFoundError, match="广州"):
        geocode_text(db_path, GUANGZHOU, "天安门", geocoder=geocoder, now=NOW)


def test_blank_text_is_rejected(db_path: Path) -> None:
    with pytest.raises(DomainValidationError):
        geocode_text(db_path, GUANGZHOU, "   ", geocoder=None, now=NOW)


def test_missing_database_is_tolerated(tmp_path: Path) -> None:
    db_path = tmp_path / "missing.db"
    geocoder = FakeGeocoder(GeoPoint(23.1065, 113.3245))

    result = geocode_text(db_path, GUANGZHOU, "珠江新城", geocoder=geocoder, now=NOW)

    assert result.source == "provider"
    # 缓存写不进去也不应该顺手创建一个空库。
    assert not db_path.exists()


def test_stale_cache_is_ignored(db_path: Path) -> None:
    geocoder = FakeGeocoder(GeoPoint(23.1065, 113.3245))
    moment = datetime.now(timezone.utc)

    geocode_text(db_path, GUANGZHOU, "珠江新城", geocoder=geocoder, now=moment)
    result = geocode_text(
        db_path,
        GUANGZHOU,
        "珠江新城",
        geocoder=geocoder,
        now=moment + timedelta(days=365),
    )

    assert result.source == "provider"
    assert len(geocoder.calls) == 2
