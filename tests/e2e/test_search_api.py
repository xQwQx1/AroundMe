from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.application.ingest import ingest_csv, ingest_seed
from app.config import get_settings
from app.infra.db.migrate import migrate
from app.main import app
from app.sources.seed import ALT_CSV_PATH

NOW = datetime(2026, 11, 12, 6, 0, tzinfo=timezone.utc)
GUANGZHOU_BBOX = (22.55, 112.95, 23.95, 114.05)


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "search-api.db"
    migrate(path)
    ingest_seed(path, now=NOW, city_bbox=GUANGZHOU_BBOX)
    ingest_csv(
        path,
        ALT_CSV_PATH,
        source_id="manual-gz",
        source_name="广州活动补充",
        kind="manual",
        reliability_prior=0.6,
        now=NOW,
        city_bbox=GUANGZHOU_BBOX,
    )
    return path


@pytest.fixture
def client(db_path: Path, monkeypatch) -> TestClient:
    monkeypatch.setenv("AROUNDME_DATABASE_PATH", str(db_path))
    get_settings.cache_clear()
    with TestClient(app) as test_client:
        yield test_client
    get_settings.cache_clear()


def test_search_returns_ranked_events(client: TestClient) -> None:
    response = client.post("/search", json={"radius_km": 20, "limit": 5})

    assert response.status_code == 200
    data = response.json()
    assert data["city"] == "广州"
    assert data["count"] == 5
    assert len(data["items"]) == 5

    # 默认“距离优先”：0.5 公里一档，档内按兴趣，档与档之间必须是从近到远。
    buckets = [int(item["distance_km"] / 0.5) for item in data["items"]]
    assert buckets == sorted(buckets)

    first = data["items"][0]
    assert first["id"]
    assert first["distance_km"] >= 0
    assert first["trust"]["level"] in {"A", "B", "C", "D"}

    # 切回综合推荐时，分数必须从高到低。
    ranked = client.post(
        "/search", json={"radius_km": 20, "limit": 5, "sort": "relevance"}
    ).json()
    scores = [item["score"] for item in ranked["items"]]
    assert scores == sorted(scores, reverse=True)


def test_search_reports_funnel_stats(client: TestClient) -> None:
    data = client.post("/search", json={"radius_km": 5}).json()

    assert data["stats"]["candidates"] == 35
    assert data["stats"]["matched"] >= data["count"]


def test_search_filters_by_budget(client: TestClient) -> None:
    data = client.post(
        "/search", json={"radius_km": 30, "budget_max_yuan": 50, "limit": 100}
    ).json()

    assert data["items"]
    for item in data["items"]:
        price = (
            item["price_max_cents"]
            if item["price_max_cents"] is not None
            else item["price_min_cents"]
        )
        assert item["is_free"] or price <= 5000


def test_search_prefers_matching_interest(client: TestClient) -> None:
    data = client.post(
        "/search",
        json={
            "radius_km": 30,
            "interests": ["爵士"],
            "limit": 3,
            "sort": "relevance",
        },
    ).json()

    assert data["items"][0]["matched_tags"] == ["爵士"]


def test_search_days_window_is_applied(client: TestClient) -> None:
    data = client.post("/search", json={"radius_km": 50, "days": 1}).json()

    assert data["stats"]["excluded_time"] > 0


def test_search_rejects_invalid_radius(client: TestClient) -> None:
    response = client.post("/search", json={"radius_km": 0})
    assert response.status_code == 422


def test_search_rejects_partial_center(client: TestClient) -> None:
    response = client.post("/search", json={"lat": 23.1})
    assert response.status_code == 422


def test_search_without_database_returns_503(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AROUNDME_DATABASE_PATH", str(tmp_path / "missing.db"))
    get_settings.cache_clear()
    try:
        with TestClient(app) as test_client:
            response = test_client.post("/search", json={})
        assert response.status_code == 503
        assert "数据库" in response.json()["detail"]
    finally:
        get_settings.cache_clear()


def test_event_detail_includes_sources_and_trust(client: TestClient) -> None:
    response = client.get("/events/seed-001")

    assert response.status_code == 200
    data = response.json()
    assert data["title"] == "广州爵士周末：三重奏现场"
    assert len(data["sources"]) == 2
    assert data["trust"]["level"] == "A"
    assert data["trust"]["reasons"]


def test_event_detail_returns_404_for_unknown_id(client: TestClient) -> None:
    response = client.get("/events/does-not-exist")

    assert response.status_code == 404
    assert "不存在" in response.json()["detail"]


def test_sources_endpoint_lists_both_sources(client: TestClient) -> None:
    data = client.get("/sources").json()

    assert data["count"] == 2
    by_id = {item["id"]: item for item in data["items"]}
    assert by_id["seed-gz"]["event_count"] == 30
    assert by_id["manual-gz"]["event_count"] == 8


def test_tags_endpoint_returns_counts(client: TestClient) -> None:
    data = client.get("/tags").json()

    assert data["count"] > 10
    assert all(item["event_count"] >= 1 for item in data["items"])


def test_health_still_works(client: TestClient) -> None:
    data = client.get("/health").json()

    assert data["status"] == "ok"
    assert data["event_count"] == 35
