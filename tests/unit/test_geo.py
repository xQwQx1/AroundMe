from __future__ import annotations

import math

import pytest

from app.domain.errors import DomainValidationError
from app.domain.geo import EARTH_RADIUS_KM, GeoPoint, haversine_km, within_radius


def test_geo_point_accepts_valid_coordinates() -> None:
    point = GeoPoint(23.1291, 113.2644)
    assert point.lat == 23.1291
    assert point.lng == 113.2644


@pytest.mark.parametrize(
    ("lat", "lng"),
    [(90.1, 0), (-90.1, 0), (0, 180.1), (0, -180.1)],
)
def test_geo_point_rejects_out_of_range(lat: float, lng: float) -> None:
    with pytest.raises(DomainValidationError):
        GeoPoint(lat, lng)


def test_distance_to_self_is_zero() -> None:
    point = GeoPoint(23.1291, 113.2644)
    assert haversine_km(point, point) == pytest.approx(0.0, abs=1e-9)


def test_one_degree_of_longitude_at_equator() -> None:
    distance = haversine_km(GeoPoint(0, 0), GeoPoint(0, 1))
    expected = EARTH_RADIUS_KM * math.pi / 180
    assert distance == pytest.approx(expected, rel=1e-6)


def test_distance_is_symmetric() -> None:
    a = GeoPoint(23.1291, 113.2644)
    b = GeoPoint(23.1065, 113.3245)
    assert haversine_km(a, b) == pytest.approx(haversine_km(b, a), rel=1e-12)


def test_within_radius_includes_boundary() -> None:
    center = GeoPoint(0, 0)
    point = GeoPoint(0, 1)
    distance = haversine_km(center, point)
    assert within_radius(center, point, distance)
    assert not within_radius(center, point, distance - 0.001)


def test_within_radius_rejects_non_positive_radius() -> None:
    center = GeoPoint(0, 0)
    with pytest.raises(DomainValidationError):
        within_radius(center, center, 0)
