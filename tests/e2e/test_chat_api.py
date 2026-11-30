from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.infra.db.connection import connect
from app.infra.db.migrate import migrate
from app.main import app


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "chat.db"
    migrate(path)
    return path


@pytest.fixture
def client(db_path: Path, monkeypatch) -> TestClient:
    monkeypatch.setenv("AROUNDME_DATABASE_PATH", str(db_path))
    get_settings.cache_clear()
    with TestClient(app) as test_client:
        yield test_client
    get_settings.cache_clear()


def test_chat_creates_session_and_persists_history(
    client: TestClient, db_path: Path
) -> None:
    first = client.post("/chat", json={"message": "这周末有什么活动"})
    assert first.status_code == 200
    data = first.json()
    session_id = data["session_id"]
    assert session_id
    assert data["answer"]
    assert data["mode"] == "fallback"  # 测试环境 LLM 关闭

    second = client.post(
        "/chat", json={"message": "再近一点", "session_id": session_id}
    )
    assert second.status_code == 200
    assert second.json()["session_id"] == session_id

    with closing(connect(db_path)) as conn:
        rows = conn.execute(
            "SELECT role, content FROM chat_message WHERE session_id = ? "
            "ORDER BY rowid",
            (session_id,),
        ).fetchall()
    assert [row["role"] for row in rows] == [
        "user",
        "assistant",
        "user",
        "assistant",
    ]
    assert rows[0]["content"] == "这周末有什么活动"


def test_chat_rejects_empty_message(client: TestClient) -> None:
    assert client.post("/chat", json={"message": ""}).status_code == 422


def test_chat_accepts_current_location(client: TestClient) -> None:
    response = client.post(
        "/chat",
        json={
            "message": "我附近有什么活动",
            "lat": 22.938,
            "lng": 113.384,
            "location_label": "番禺区",
        },
    )
    assert response.status_code == 200
    assert response.json()["session_id"]


def test_chat_accepts_typed_location_text(client: TestClient) -> None:
    response = client.post(
        "/chat",
        json={"message": "这附近有什么", "location_text": "番禺广场"},
    )
    assert response.status_code == 200


def test_chat_rejects_half_a_coordinate(client: TestClient) -> None:
    response = client.post(
        "/chat", json={"message": "在附近吗", "lat": 22.938}
    )
    assert response.status_code == 422


def test_chat_history_restores_messages(client: TestClient) -> None:
    first = client.post("/chat", json={"message": "这周末有什么活动"}).json()
    session_id = first["session_id"]

    history = client.get(f"/chat/{session_id}")
    assert history.status_code == 200
    data = history.json()
    assert data["session_id"] == session_id
    assert [item["role"] for item in data["messages"]] == ["user", "assistant"]
    assert data["messages"][0]["content"] == "这周末有什么活动"
    assert data["messages"][1]["content"] == first["answer"]


def test_chat_history_is_empty_for_unknown_session(client: TestClient) -> None:
    data = client.get("/chat/nope").json()
    assert data["messages"] == []


def test_chat_response_exposes_replans_field(client: TestClient) -> None:
    data = client.post("/chat", json={"message": "这周末有什么活动"}).json()
    assert data["replans"] == []

