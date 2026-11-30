from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.application.ingest import ingest_seed
from app.config import get_settings
from app.infra.db.migrate import migrate
from app.main import app

NOW = datetime(2026, 11, 12, 6, 0, tzinfo=timezone.utc)
GUANGZHOU_BBOX = (22.55, 112.95, 23.95, 114.05)


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "profile-api.db"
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


def test_profile_created_on_first_read(client: TestClient) -> None:
    data = client.get("/profile/demo").json()

    assert data["id"] == "demo"
    assert data["interests"] == {}


def test_feedback_updates_profile(client: TestClient) -> None:
    response = client.post(
        "/feedback",
        json={"profile_id": "demo", "event_id": "seed-001", "action": "save"},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["action"] == "save"
    assert data["profile"]["interests"]["爵士"] == pytest.approx(0.2)


def test_feedback_unknown_event_returns_404(client: TestClient) -> None:
    response = client.post(
        "/feedback",
        json={"profile_id": "demo", "event_id": "nope", "action": "save"},
    )

    assert response.status_code == 404


def test_feedback_rejects_unknown_action(client: TestClient) -> None:
    response = client.post(
        "/feedback",
        json={"profile_id": "demo", "event_id": "seed-001", "action": "like"},
    )

    assert response.status_code == 422


def test_search_with_profile_returns_reasons_and_components(
    client: TestClient,
) -> None:
    data = client.post(
        "/search",
        json={
            "profile_id": "demo",
            "radius_km": 50,
            "budget_max_yuan": 1000,
            "interests": ["爵士"],
            "limit": 5,
            "sort": "relevance",
        },
    ).json()

    assert data["items"]
    first = data["items"][0]
    assert first["reasons"]
    assert "components" in first
    assert first["matched_tags"] == ["爵士"]


def test_hidden_event_ranks_lower(client: TestClient) -> None:
    client.post(
        "/feedback",
        json={"profile_id": "demo", "event_id": "seed-014", "action": "hide"},
    )

    data = client.post(
        "/search",
        json={
            "profile_id": "demo",
            "radius_km": 50,
            "budget_max_yuan": 1000,
            "limit": 5,
        },
    ).json()

    ids = [item["id"] for item in data["items"]]
    assert ids
    assert ids[0] != "seed-014"
