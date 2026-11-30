from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.application.venue_service import seed_venues
from app.config import get_settings
from app.infra.db.migrate import migrate
from app.main import app


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "venues-api.db"
    migrate(path)
    seed_venues(path)
    return path


@pytest.fixture
def client(db_path: Path, monkeypatch) -> TestClient:
    monkeypatch.setenv("AROUNDME_DATABASE_PATH", str(db_path))
    get_settings.cache_clear()
    with TestClient(app) as test_client:
        yield test_client
    get_settings.cache_clear()


def test_search_venues_returns_seed_data(client: TestClient) -> None:
    response = client.post(
        "/venues/search",
        json={
            "lat": 23.1291,
            "lng": 113.2644,
            "radius_km": 6,
            "categories": ["公园"],
            "limit": 10,
        },
    )

    assert response.status_code == 200
    data = response.json()
    assert data["count"] > 0
    assert "公园" in data["categories"]
    first = data["items"][0]
    assert first["category"] == "公园"
    assert first["distance_km"] >= 0
    assert first["map_url"].startswith("https://uri.amap.com/marker")
    distances = [item["distance_km"] for item in data["items"]]
    assert distances == sorted(distances)


def test_search_venues_rejects_partial_center(client: TestClient) -> None:
    response = client.post("/venues/search", json={"lat": 23.1, "radius_km": 5})

    assert response.status_code == 422


def test_refresh_without_key_returns_503(client: TestClient) -> None:
    response = client.post(
        "/venues/refresh",
        json={"lat": 23.1291, "lng": 113.2644, "radius_km": 5},
    )

    assert response.status_code == 503
    assert "key" in response.json()["detail"]
