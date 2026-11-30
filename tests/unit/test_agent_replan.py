"""critic / 重规划：结果不够时换一种查法再试，且不能无限重试。"""

from __future__ import annotations

import json
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

from app.agent.runner import run_agent
from app.application.ingest import ingest_seed
from app.config import Settings
from app.domain.geo import GeoPoint
from app.infra.db.connection import connect
from app.infra.db.migrate import migrate

NOW = datetime(2026, 11, 12, 6, 0, tzinfo=timezone.utc)
GUANGZHOU_BBOX = (22.55, 112.95, 23.95, 114.05)
# 种子活动在市中心附近：0.5 公里内没有，2 公里内就有 3 条。
CITY = GeoPoint(23.1291, 113.2644)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    db_path = tmp_path / "replan.db"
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


def _answer(text: str) -> dict:
    return {"choices": [{"message": {"role": "assistant", "content": text}}]}


def _revision(retry: bool, hint: str, steps: list[str] | None = None) -> dict:
    return _answer(json.dumps({"retry": retry, "hint": hint, "steps": steps or []}))


def _client(queue: list[dict], requests: list[dict]) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        return httpx.Response(200, json=queue.pop(0))

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_agent_replans_when_first_search_is_empty(settings: Settings) -> None:
    requests: list[dict] = []
    queue = [
        _tool_call("search_events", {"radius_km": 0.5}, call_id="call-1"),
        _answer("附近 0.5 公里内没有活动。"),
        _revision(True, "把半径放大到 2 公里再搜一次", ["radius_km=2"]),
        _tool_call("search_events", {"radius_km": 2}, call_id="call-2"),
        _answer("放大半径后找到 3 个活动。"),
    ]

    with _client(queue, requests) as client:
        result = run_agent(
            settings, "附近有什么活动", client=client, now=NOW, current_location=CITY
        )

    searches = [entry for entry in result.trace if entry.tool == "search_events"]
    assert len(searches) == 2
    assert searches[0].result["count"] == 0
    assert searches[1].result["count"] == 3
    assert len(result.replans) == 1
    replan = result.replans[0]
    assert replan.problems == ("活动搜索 0 条",)
    assert "2 公里" in replan.hint
    assert replan.steps == ("radius_km=2",)
    assert result.steps == 4  # 两轮各 2 次模型调用
    assert result.answer == "放大半径后找到 3 个活动。"
    # 第二轮请求里必须带上“上一轮为什么不够”，否则模型只会重复同一个调用。
    second_round = json.dumps(requests[3]["messages"], ensure_ascii=False)
    assert "上一轮结果不足" in second_round
    assert "radius_km=2" in second_round


def test_agent_stops_when_critic_says_no_hope(settings: Settings) -> None:
    requests: list[dict] = []
    queue = [
        _tool_call("search_events", {"radius_km": 0.5}, call_id="call-1"),
        _answer("附近没有活动。"),
        _revision(False, "这个区域确实没有活动，再查也没用"),
    ]

    with _client(queue, requests) as client:
        result = run_agent(
            settings, "附近有什么活动", client=client, now=NOW, current_location=CITY
        )

    assert len([entry for entry in result.trace if entry.tool == "search_events"]) == 1
    assert result.replans == ()
    assert result.answer == "附近没有活动。"


def test_agent_respects_max_replans_zero(settings: Settings) -> None:
    requests: list[dict] = []
    queue = [
        _tool_call("search_events", {"radius_km": 0.5}, call_id="call-1"),
        _answer("附近没有活动。"),
    ]
    settings = settings.model_copy(update={"agent_max_replans": 0})

    with _client(queue, requests) as client:
        result = run_agent(
            settings, "附近有什么活动", client=client, now=NOW, current_location=CITY
        )

    assert result.replans == ()
    assert len(requests) == 2  # 没有评审请求


def test_agent_does_not_replan_when_budget_runs_out(settings: Settings) -> None:
    requests: list[dict] = []
    queue = [
        _tool_call("search_events", {"radius_km": 0.5}, call_id="call-1"),
    ]
    settings = settings.model_copy(update={"agent_max_steps": 1})

    with _client(queue, requests) as client:
        result = run_agent(
            settings, "附近有什么活动", client=client, now=NOW, current_location=CITY
        )

    assert result.stopped_reason == "max_steps"
    assert result.replans == ()
    assert len(requests) == 1


def test_agent_does_not_replan_for_chit_chat(settings: Settings) -> None:
    requests: list[dict] = []
    queue = [_answer("你好，我是 AroundMe。")]

    with _client(queue, requests) as client:
        result = run_agent(settings, "你好", client=client, now=NOW)

    assert result.replans == ()
    assert len(requests) == 1


def test_replan_is_recorded_in_tool_call_table(settings: Settings) -> None:
    requests: list[dict] = []
    queue = [
        _tool_call("search_events", {"radius_km": 0.5}, call_id="call-1"),
        _answer("没有。"),
        _revision(True, "放大半径", ["radius_km=2"]),
        _tool_call("search_events", {"radius_km": 2}, call_id="call-2"),
        _answer("找到了。"),
    ]

    with _client(queue, requests) as client:
        run_agent(
            settings, "附近有什么活动", client=client, now=NOW, current_location=CITY
        )

    with closing(connect(settings.database_path)) as conn:
        rows = conn.execute("SELECT step FROM tool_call ORDER BY rowid").fetchall()

    assert len(rows) == 2
