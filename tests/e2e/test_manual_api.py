from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.application.geocoding import GeocodeHit
from app.config import get_settings
from app.domain.geo import GeoPoint
from app.infra.db.migrate import migrate
from app.main import app

NOW = datetime(2026, 11, 18, 2, 0, tzinfo=timezone.utc)

PAYLOAD = {
    "title": "话剧《测试之夜》",
    "start_at": "2026-11-25T19:30:00+08:00",
    "end_at": "2026-11-25T21:30:00+08:00",
    "summary": "一部用于测试的手动导入活动",
    "venue_name": "广州大剧院",
    "address": "广州市天河区珠江东路1号",
    "city": "广州",
    "price_min_cents": 18000,
    "price_max_cents": 38000,
    "is_free": False,
    "tags": ["话剧", "演出"],
    "booking_url": "https://example.com/show/1",
    "source_url": "https://example.com/show/1",
    "location_text": "广州大剧院",
}


class FakeGeocoder:
    provider = "fake"

    def geocode(self, text: str, *, city: str | None = None) -> GeocodeHit:
        return GeocodeHit(
            point=GeoPoint(23.117, 113.321),
            formatted_address="广州大剧院",
            district="天河区",
        )


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "manual.db"
    migrate(path)
    return path


@pytest.fixture
def client(db_path: Path, monkeypatch) -> TestClient:
    monkeypatch.setenv("AROUNDME_DATABASE_PATH", str(db_path))
    get_settings.cache_clear()
    with TestClient(app) as test_client:
        yield test_client
    get_settings.cache_clear()


def test_save_event_creates_and_reads_back(client: TestClient) -> None:
    response = client.post("/events", json=PAYLOAD)

    assert response.status_code == 200
    data = response.json()
    assert data["created"] is True
    assert data["merged"] is False
    assert data["geocoded"] is False  # 测试环境没有地图 key

    detail = client.get(f"/events/{data['event_id']}")
    assert detail.status_code == 200
    event = detail.json()
    assert event["title"] == "话剧《测试之夜》"
    assert event["venue_name"] == "广州大剧院"
    assert event["price_min_cents"] == 18000
    assert event["sources"][0]["source_id"] == "manual-import"


def test_save_same_event_twice_merges(client: TestClient) -> None:
    first = client.post("/events", json=PAYLOAD).json()
    second = client.post("/events", json=PAYLOAD).json()

    assert first["created"] is True
    assert second["created"] is False
    assert second["merged"] is True
    assert second["event_id"] == first["event_id"]


def test_save_event_geocodes_when_key_available(
    client: TestClient, monkeypatch
) -> None:
    monkeypatch.setattr(
        "app.api.manual.geocoder_from_settings", lambda _settings: FakeGeocoder()
    )

    data = client.post("/events", json=PAYLOAD).json()

    assert data["geocoded"] is True
    event = client.get(f"/events/{data['event_id']}").json()
    assert event["lat"] == pytest.approx(23.117)
    assert event["lng"] == pytest.approx(113.321)


def test_save_event_rejects_end_before_start(client: TestClient) -> None:
    payload = {**PAYLOAD, "end_at": "2026-11-25T18:00:00+08:00"}

    assert client.post("/events", json=payload).status_code == 422


def test_save_event_rejects_blank_title(client: TestClient) -> None:
    payload = {**PAYLOAD, "title": ""}

    assert client.post("/events", json=payload).status_code == 422


def test_save_event_rejects_non_http_source_url(client: TestClient) -> None:
    payload = {**PAYLOAD, "source_url": "javascript:alert(1)"}

    assert client.post("/events", json=payload).status_code == 422
