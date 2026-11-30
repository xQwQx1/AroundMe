"""记忆仓储与上下文编排。"""

from __future__ import annotations

import json
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

from app.application.memory import (
    conversation_summary,
    memory_brief,
    refresh_summary,
    remember_message,
)
from app.domain.enums import BudgetLevel
from app.domain.models import UserProfile
from app.infra.db.connection import connect
from app.infra.db.migrate import migrate
from app.infra.db.repositories.chat_repo import ChatRepository
from app.infra.db.repositories.memory_repo import MemoryRepository
from app.infra.db.repositories.profile_repo import ProfileRepository
from app.llm.client import ChatConfig

NOW = datetime(2026, 11, 24, 3, 0, tzinfo=timezone.utc)
CONFIG = ChatConfig(base_url="https://api.example.com/v1", model="m", api_key="k")


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "memory.db"
    migrate(path)
    return path


def _llm_client(payload: dict) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": json.dumps(payload, ensure_ascii=False)}}
                ]
            },
        )

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_repeated_memory_gets_more_confident(db_path: Path) -> None:
    conn = connect(db_path)
    try:
        with conn:
            repo = MemoryRepository(conn)
            repo.upsert("u1", kind="interest", value="爵士", now=NOW)
            repo.upsert("u1", kind="interest", value="爵士", now=NOW)
    finally:
        conn.close()

    with closing(connect(db_path)) as conn:
        items = MemoryRepository(conn).list("u1")

    assert len(items) == 1
    assert items[0].hits == 2
    assert items[0].confidence == pytest.approx(0.65)


def test_remember_message_writes_extracted_facts(db_path: Path) -> None:
    with _llm_client(
        {"facts": [{"kind": "area", "value": "番禺区"}, {"kind": "interest", "value": "散步"}]}
    ) as client:
        facts = remember_message(
            db_path, "u1", "我住在番禺区，平时喜欢散步", llm_config=CONFIG, client=client
        )

    assert [fact.value for fact in facts] == ["番禺区", "散步"]
    with closing(connect(db_path)) as conn:
        stored = MemoryRepository(conn).list("u1")
    assert {item.value for item in stored} == {"番禺区", "散步"}


def test_remember_message_skips_chit_chat(db_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("闲聊不该调用模型")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        facts = remember_message(
            db_path, "u1", "你好", llm_config=CONFIG, client=client
        )

    assert facts == ()


def test_area_memory_is_normalized(db_path: Path) -> None:
    with _llm_client({"facts": [{"kind": "area", "value": "番禺"}]}) as client:
        remember_message(
            db_path, "u1", "我住在番禺", llm_config=CONFIG, client=client
        )

    with closing(connect(db_path)) as conn:
        stored = MemoryRepository(conn).list("u1")
    assert [item.value for item in stored] == ["番禺区"]


def test_memory_brief_merges_profile_interests(db_path: Path) -> None:
    conn = connect(db_path)
    try:
        with conn:
            MemoryRepository(conn).upsert("u1", kind="area", value="番禺区", now=NOW)
            ProfileRepository(conn).upsert(
                UserProfile(
                    id="u1",
                    home=None,
                    interests=(("展览", 0.8), ("爵士", 0.4)),
                    budget_level=BudgetLevel.MEDIUM,
                    default_radius_km=5.0,
                )
            )
    finally:
        conn.close()

    lines = memory_brief(db_path, "u1")

    assert any("番禺区" in line for line in lines)
    assert any("展览" in line for line in lines)


def test_memory_brief_is_empty_for_new_user(db_path: Path) -> None:
    assert memory_brief(db_path, "nobody") == ()


def test_refresh_summary_rolls_old_messages(db_path: Path) -> None:
    conn = connect(db_path)
    try:
        with conn:
            repo = ChatRepository(conn)
            for index in range(20):
                role = "user" if index % 2 == 0 else "assistant"
                repo.append("s1", role, f"消息 {index}")
    finally:
        conn.close()

    with _llm_client({"summary": "用户想找周末爵士，预算 150"}) as client:
        summary = refresh_summary(db_path, "s1", llm_config=CONFIG, client=client)

    assert summary == "用户想找周末爵士，预算 150"
    assert conversation_summary(db_path, "s1") == summary
    with closing(connect(db_path)) as conn:
        payload = ChatRepository(conn).summary("s1")
    assert payload is not None
    assert payload["covered_count"] == 12  # 20 条 - 回放窗口 8


def test_refresh_summary_waits_until_enough_new_messages(db_path: Path) -> None:
    conn = connect(db_path)
    try:
        with conn:
            repo = ChatRepository(conn)
            for index in range(10):
                repo.append("s2", "user", f"消息 {index}")
    finally:
        conn.close()

    assert (
        refresh_summary(db_path, "s2", llm_config=CONFIG, client=None) is None
    )


def test_refresh_summary_without_llm(db_path: Path) -> None:
    assert refresh_summary(db_path, "s3", llm_config=None) is None
