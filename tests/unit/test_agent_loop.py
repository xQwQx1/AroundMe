from __future__ import annotations

import json
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

from app.agent.runner import MAX_STEPS, run_agent
from app.application.ingest import ingest_seed
from app.config import Settings
from app.infra.db.connection import connect
from app.infra.db.migrate import migrate

NOW = datetime(2026, 11, 12, 6, 0, tzinfo=timezone.utc)
GUANGZHOU_BBOX = (22.55, 112.95, 23.95, 114.05)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    db_path = tmp_path / "agent.db"
    migrate(db_path)
    ingest_seed(db_path, now=NOW, city_bbox=GUANGZHOU_BBOX)
    return Settings(
        _env_file=None,
        database_path=db_path,
        enable_llm=True,
        llm_api_key="sk-test",
    )


def _tool_call(name: str, arguments: dict, call_id: str = "call-1") -> dict:
    return {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": call_id,
                            "type": "function",
                            "function": {
                                "name": name,
                                "arguments": json.dumps(arguments, ensure_ascii=False),
                            },
                        }
                    ],
                }
            }
        ]
    }


def _answer(text: str, *, tokens: int = 0) -> dict:
    payload: dict = {
        "choices": [{"message": {"role": "assistant", "content": text}}]
    }
    if tokens:
        payload["usage"] = {"prompt_tokens": tokens, "completion_tokens": 0}
    return payload


def _client(responses: list) -> httpx.Client:
    queue = list(responses)

    def handler(request: httpx.Request) -> httpx.Response:
        item = queue.pop(0)
        if isinstance(item, httpx.Response):
            return item
        return httpx.Response(200, json=item)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_agent_runs_search_then_answers(settings: Settings) -> None:
    responses = [
        _tool_call("search_events", {"radius_km": 20, "limit": 3}),
        _answer("给你推荐这三个活动。"),
    ]

    with _client(responses) as client:
        result = run_agent(settings, "找点活动", client=client, now=NOW)

    assert result.mode == "agent"
    assert result.answer == "给你推荐这三个活动。"
    assert [entry.tool for entry in result.trace] == ["search_events"]
    assert result.trace[0].status == "ok"
    assert len(result.items) == 3
    assert result.stopped_reason is None


def test_agent_observes_tool_error_then_retries(settings: Settings) -> None:
    responses = [
        _tool_call("search_events", {"radius_km": 0}),
        _tool_call("search_events", {"radius_km": 20, "limit": 2}, call_id="call-2"),
        _answer("改大半径后找到了。"),
    ]

    with _client(responses) as client:
        result = run_agent(settings, "附近有什么", client=client, now=NOW)

    assert [entry.status for entry in result.trace] == ["error", "ok"]
    assert "参数不合法" in result.trace[0].summary
    assert len(result.items) == 2


def test_agent_stops_after_max_steps(settings: Settings) -> None:
    responses = [
        _tool_call("search_events", {"radius_km": 5}, call_id=f"call-{index}")
        for index in range(MAX_STEPS)
    ]

    with _client(responses) as client:
        result = run_agent(settings, "一直搜", client=client, now=NOW)

    assert result.stopped_reason == "max_steps"
    assert result.steps == MAX_STEPS
    assert result.answer


def test_agent_stops_on_token_budget(settings: Settings) -> None:
    with _client([_answer("继续", tokens=30_000)]) as client:
        result = run_agent(settings, "找活动", client=client, now=NOW)

    assert result.stopped_reason == "tokens"
    assert result.steps == 1


def test_agent_falls_back_when_llm_fails_first(settings: Settings) -> None:
    with _client([httpx.Response(500, text="boom")]) as client:
        result = run_agent(settings, "周末想听音乐", client=client, now=NOW)

    assert result.mode == "fallback"
    assert result.steps == 0
    assert "LLM 调用失败" in result.answer
    assert result.items


def test_agent_keeps_results_when_llm_fails_later(settings: Settings) -> None:
    responses = [
        _tool_call("search_events", {"radius_km": 20}),
        httpx.Response(500, text="boom"),
    ]

    with _client(responses) as client:
        result = run_agent(settings, "找活动", client=client, now=NOW)

    assert result.mode == "agent"
    assert result.stopped_reason == "llm_error"
    assert result.items


def test_agent_without_llm_uses_fallback(tmp_path: Path) -> None:
    db_path = tmp_path / "fallback.db"
    migrate(db_path)
    ingest_seed(db_path, now=NOW, city_bbox=GUANGZHOU_BBOX)
    settings = Settings(
        _env_file=None,
        database_path=db_path,
        enable_llm=False,
    )

    result = run_agent(settings, "周末想听音乐，预算100以内", now=NOW)

    assert result.mode == "fallback"
    assert result.steps == 0
    assert result.trace == ()
    assert result.stopped_reason == "LLM 未启用"
    assert result.items


def test_agent_records_tool_calls(settings: Settings) -> None:
    responses = [
        _tool_call("search_events", {"radius_km": 20}),
        _answer("好了。"),
    ]

    with _client(responses) as client:
        run_agent(settings, "找活动", client=client, now=NOW)

    with closing(connect(settings.database_path)) as conn:
        rows = conn.execute(
            "SELECT step, tool_name, status FROM tool_call ORDER BY step"
        ).fetchall()

    assert len(rows) == 1
    assert rows[0]["tool_name"] == "search_events"
    assert rows[0]["status"] == "ok"
