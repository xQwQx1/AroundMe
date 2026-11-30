from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.application.geocoding import GeocodeHit
from app.application.ingest import ingest_seed
from app.config import get_settings
from app.domain.geo import GeoPoint
from app.infra.db.migrate import migrate
from app.main import app

NOW = datetime(2026, 11, 12, 6, 0, tzinfo=timezone.utc)
GUANGZHOU_BBOX = (22.55, 112.95, 23.95, 114.05)


class FakeGeocoder:
    provider = "fake"

    def geocode(self, text: str, *, city: str | None = None) -> GeocodeHit:
        return GeocodeHit(
            point=GeoPoint(23.1065, 113.3245),
            formatted_address=text,
            district="天河区",
        )


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "geocode-api.db"
    migrate(path)
    ingest_seed(path, now=NOW, city_bbox=GUANGZHOU_BBOX)
    return path


@pytest.fixture
def client(db_path: Path, monkeypatch) -> TestClient:
    monkeypatch.setenv("AROUNDME_DATABASE_PATH", str(db_path))
    get_settings.cache_clear()
    with TestClient(app) as test_client:
        yield test_client
    get_settings.cache_clear()


def test_geocode_without_key_returns_503(client: TestClient) -> None:
    response = client.post("/geocode", json={"text": "珠江新城"})

    assert response.status_code == 503
    assert "AROUNDME_TENCENT_MAP_KEY" in response.json()["detail"]


def test_geocode_returns_coordinates_and_caches(
    client: TestClient, monkeypatch
) -> None:
    monkeypatch.setattr(
        "app.api.geocode.geocoder_from_settings", lambda _settings: FakeGeocoder()
    )

    first = client.post("/geocode", json={"text": "珠江新城"})
    assert first.status_code == 200

    data = first.json()
    assert data["lat"] == pytest.approx(23.1065)
    assert data["lng"] == pytest.approx(113.3245)
    assert data["district"] == "天河区"
    assert data["source"] == "provider"
    assert data["provider"] == "fake"

    second = client.post("/geocode", json={"text": "珠江新城"}).json()
    assert second["source"] == "cache"


def test_geocode_rejects_blank_text(client: TestClient) -> None:
    response = client.post("/geocode", json={"text": ""})
    assert response.status_code == 422


def test_search_with_location_text(
    client: TestClient, monkeypatch
) -> None:
    monkeypatch.setattr(
        "app.api.search.geocoder_from_settings", lambda _settings: FakeGeocoder()
    )

    response = client.post(
        "/search", json={"location_text": "珠江新城", "radius_km": 2}
    )

    assert response.status_code == 200
    assert response.json()["location_label"] == "珠江新城"


def test_search_with_location_text_without_key_returns_503(
    client: TestClient,
) -> None:
    response = client.post("/search", json={"location_text": "珠江新城"})

    assert response.status_code == 503
    assert "AROUNDME_TENCENT_MAP_KEY" in response.json()["detail"]


def test_search_rejects_location_and_coordinates_together(
    client: TestClient,
) -> None:
    response = client.post(
        "/search",
        json={"location_text": "珠江新城", "lat": 23.1, "lng": 113.2},
    )

    assert response.status_code == 422
