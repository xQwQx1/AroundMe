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
    path = tmp_path / "agent-api.db"
    migrate(path)
    ingest_seed(path, now=NOW, city_bbox=GUANGZHOU_BBOX)
    return path


@pytest.fixture
def client(db_path: Path, monkeypatch) -> TestClient:
    monkeypatch.setenv("AROUNDME_DATABASE_PATH", str(db_path))
    monkeypatch.setenv("AROUNDME_ENABLE_AGENT", "true")
    get_settings.cache_clear()
    with TestClient(app) as test_client:
        yield test_client
    get_settings.cache_clear()


def test_agent_disabled_returns_503(db_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AROUNDME_DATABASE_PATH", str(db_path))
    monkeypatch.setenv("AROUNDME_ENABLE_AGENT", "false")
    get_settings.cache_clear()
    try:
        with TestClient(app) as test_client:
            response = test_client.post("/agent", json={"question": "找点活动"})
        assert response.status_code == 503
        assert "ENABLE_AGENT" in response.json()["detail"]
    finally:
        get_settings.cache_clear()


def test_agent_falls_back_without_llm(client: TestClient) -> None:
    response = client.post(
        "/agent", json={"question": "周末想听音乐，预算100以内"}
    )

    assert response.status_code == 200
    data = response.json()
    assert data["mode"] == "fallback"
    assert data["steps"] == 0
    assert data["trace"] == []
    assert "找到" in data["answer"]
    assert data["items"]


def test_agent_rejects_blank_question(client: TestClient) -> None:
    assert client.post("/agent", json={"question": ""}).status_code == 422
