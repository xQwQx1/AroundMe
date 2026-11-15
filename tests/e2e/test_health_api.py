from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.application.ingest import ingest_seed
from app.config import get_settings
from app.infra.db.migrate import migrate
from app.main import app


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _client(db_path, monkeypatch) -> TestClient:
    monkeypatch.setenv("AROUNDME_DATABASE_PATH", str(db_path))
    get_settings.cache_clear()
    return TestClient(app)


def test_health_endpoint_reports_seed_data(tmp_path, monkeypatch) -> None:
    db_path = tmp_path / "api.db"
    migrate(db_path)
    ingest_seed(db_path)

    with _client(db_path, monkeypatch) as client:
        response = client.get("/health")

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["city"] == "广州"
    assert data["event_count"] == 30
    assert data["schema_version"] == "002_ingestion_merged"


def test_health_endpoint_reports_missing_database(tmp_path, monkeypatch) -> None:
    db_path = tmp_path / "missing.db"

    with _client(db_path, monkeypatch) as client:
        response = client.get("/health")

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "degraded"
    assert data["database"] == "missing"
