from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.infra.db.migrate import migrate
from app.main import app


@pytest.fixture
def client(tmp_path: Path, monkeypatch) -> TestClient:
    db_path = tmp_path / "route-api.db"
    migrate(db_path)
    monkeypatch.setenv("AROUNDME_DATABASE_PATH", str(db_path))
    get_settings.cache_clear()
    with TestClient(app) as test_client:
        yield test_client
    get_settings.cache_clear()


def test_route_without_map_key_returns_503(client: TestClient) -> None:
    response = client.post(
        "/route",
        json={
            "origin_text": "番禺广场",
            "destination_text": "广州塔",
            "mode": "walking",
        },
    )

    assert response.status_code == 503
    assert "key" in response.json()["detail"]


def test_route_requires_destination(client: TestClient) -> None:
    response = client.post("/route", json={"origin_text": "番禺广场"})

    assert response.status_code == 422
