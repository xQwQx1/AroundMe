from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.application.ingest import ingest_seed
from app.config import get_settings
from app.infra.db.migrate import migrate
from app.llm.schema import ExtractedEvent, ExtractResult
from app.main import app

NOW = datetime(2026, 11, 12, 6, 0, tzinfo=timezone.utc)
GUANGZHOU_BBOX = (22.55, 112.95, 23.95, 114.05)


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "parse.db"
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


def test_parse_uses_rules_when_llm_disabled(client: TestClient) -> None:
    response = client.post(
        "/parse", json={"text": "周末想听音乐，预算100以内"}
    )

    assert response.status_code == 200
    data = response.json()
    assert data["source"] == "rules"
    assert data["query"]["days"] == 7
    assert data["query"]["budget_max_yuan"] == 100
    assert "音乐" in data["query"]["interests"]
    assert data["warnings"] == []


def test_parse_vague_text_returns_empty_query(client: TestClient) -> None:
    data = client.post("/parse", json={"text": "随便看看"}).json()

    assert data["source"] == "rules"
    assert data["query"]["interests"] == []
    assert data["query"]["budget_max_yuan"] is None


def test_parse_rejects_blank_text(client: TestClient) -> None:
    assert client.post("/parse", json={"text": ""}).status_code == 422


def test_extract_requires_llm(client: TestClient, monkeypatch) -> None:
    monkeypatch.setenv("AROUNDME_ENABLE_LLM", "false")
    get_settings.cache_clear()

    response = client.post("/extract", json={"text": "某活动介绍"})

    assert response.status_code == 503
    assert "LLM" in response.json()["detail"]


def test_extract_returns_mocked_event(db_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AROUNDME_DATABASE_PATH", str(db_path))
    monkeypatch.setenv("AROUNDME_ENABLE_LLM", "true")
    monkeypatch.setenv("AROUNDME_LLM_API_KEY", "sk-test")

    fake = ExtractResult(
        event=ExtractedEvent(
            title="测试活动",
            start_at=datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc),
            city="广州",
            confidence=0.8,
        ),
        warnings=("没有识别到具体地点",),
    )
    monkeypatch.setattr(
        "app.api.parse.extract_event_from_text", lambda *args, **kwargs: fake
    )

    get_settings.cache_clear()
    try:
        with TestClient(app) as test_client:
            response = test_client.post("/extract", json={"text": "测试活动介绍"})
    finally:
        get_settings.cache_clear()

    assert response.status_code == 200
    data = response.json()
    assert data["event"]["title"] == "测试活动"
    assert data["warnings"] == ["没有识别到具体地点"]
