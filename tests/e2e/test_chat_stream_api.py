"""SSE 接口：事件序列、落库、agent_run 轨迹。"""

from __future__ import annotations

import json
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
    path = tmp_path / "stream.db"
    migrate(path)
    return path


@pytest.fixture
def client(db_path: Path, monkeypatch) -> TestClient:
    monkeypatch.setenv("AROUNDME_DATABASE_PATH", str(db_path))
    get_settings.cache_clear()
    with TestClient(app) as test_client:
        yield test_client
    get_settings.cache_clear()


def _events(body: str) -> list[tuple[str, dict]]:
    parsed: list[tuple[str, dict]] = []
    event = "message"
    for line in body.splitlines():
        if line.startswith("event:"):
            event = line[len("event:") :].strip()
        elif line.startswith("data:"):
            payload = json.loads(line[len("data:") :].strip())
            parsed.append((event, payload))
    return parsed


def test_chat_stream_emits_start_and_done(client: TestClient) -> None:
    with client.stream(
        "POST", "/chat/stream", json={"message": "这周末有什么活动"}
    ) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        body = "".join(response.iter_text())

    events = _events(body)
    assert events[0][0] == "start"
    assert events[0][1]["session_id"]
    assert events[-1][0] == "done"
    done = events[-1][1]
    assert done["answer"]
    assert done["mode"] == "fallback"  # 测试环境 LLM 关闭


def test_chat_stream_records_agent_run(client: TestClient, db_path: Path) -> None:
    with client.stream(
        "POST", "/chat/stream", json={"message": "番禺附近有什么"}
    ) as response:
        body = "".join(response.iter_text())

    session_id = _events(body)[0][1]["session_id"]

    with closing(connect(db_path)) as conn:
        rows = conn.execute(
            "SELECT question, mode, session_id FROM agent_run ORDER BY rowid"
        ).fetchall()
        chat_rows = conn.execute(
            "SELECT role FROM chat_message WHERE session_id = ? ORDER BY rowid",
            (session_id,),
        ).fetchall()

    assert len(rows) == 1
    assert rows[0]["question"] == "番禺附近有什么"
    assert rows[0]["session_id"] == session_id
    assert [row["role"] for row in chat_rows] == ["user", "assistant"]


def test_chat_stream_rejects_empty_message(client: TestClient) -> None:
    assert client.post("/chat/stream", json={"message": ""}).status_code == 422
