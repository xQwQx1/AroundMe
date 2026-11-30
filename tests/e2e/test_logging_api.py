"""日志与请求 id 的端到端行为。"""

from __future__ import annotations

import logging
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.infra.db.migrate import migrate
from app.main import app


@pytest.fixture
def client(tmp_path: Path, monkeypatch) -> TestClient:
    path = tmp_path / "logging.db"
    migrate(path)
    monkeypatch.setenv("AROUNDME_DATABASE_PATH", str(path))
    get_settings.cache_clear()
    with TestClient(app) as test_client:
        yield test_client
    get_settings.cache_clear()


def test_response_carries_request_id(client: TestClient) -> None:
    response = client.get("/health")
    assert re.fullmatch(r"[0-9a-f]{8}", response.headers["x-request-id"])


def test_chat_turn_is_logged(client: TestClient, caplog) -> None:
    with caplog.at_level(logging.INFO, logger="app.api.chat"):
        client.post("/chat", json={"message": "这周末有什么活动"})

    messages = [record.getMessage() for record in caplog.records]
    assert any("chat turn" in message for message in messages)


def test_api_key_is_not_logged(client: TestClient, caplog, monkeypatch) -> None:
    monkeypatch.setenv("AROUNDME_TENCENT_MAP_KEY", "sk-should-not-appear")
    get_settings.cache_clear()

    with caplog.at_level(logging.DEBUG):
        client.post("/chat", json={"message": "附近有什么好吃的"})

    assert "sk-should-not-appear" not in caplog.text
