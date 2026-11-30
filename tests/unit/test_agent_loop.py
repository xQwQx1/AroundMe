from __future__ import annotations

import json
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

from app.agent.runner import MAX_STEPS, run_agent
from app.application.geocoding import GeocodeHit
from app.application.ingest import ingest_seed
from app.config import Settings
from app.domain.geo import GeoPoint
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


def _sse_body(chunks: list[dict]) -> bytes:
    lines = [f"data: {json.dumps(chunk, ensure_ascii=False)}" for chunk in chunks]
    lines.append("data: [DONE]")
    return ("\n\n".join(lines) + "\n\n").encode("utf-8")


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


def test_agent_respects_configured_max_steps(settings: Settings) -> None:
    custom = settings.model_copy(update={"agent_max_steps": 2})
    responses = [
        _tool_call("search_events", {"radius_km": 5}, call_id=f"call-{index}")
        for index in range(2)
    ]

    with _client(responses) as client:
        result = run_agent(custom, "一直搜", client=client, now=NOW)

    assert result.stopped_reason == "max_steps"
    assert result.steps == 2


def test_agent_can_resolve_location_then_search(
    settings: Settings, monkeypatch
) -> None:
    class FakeGeocoder:
        provider = "fake"

        def geocode(self, text: str, *, city: str | None = None) -> GeocodeHit:
            return GeocodeHit(
                point=GeoPoint(23.1065, 113.3245),
                formatted_address="珠江新城",
                district="天河区",
            )

    monkeypatch.setattr(
        "app.agent.runner.geocoder_from_settings", lambda _settings: FakeGeocoder()
    )

    responses = [
        _tool_call("resolve_location", {"text": "珠江新城"}, call_id="call-1"),
        _tool_call("search_events", {"radius_km": 2}, call_id="call-2"),
        _answer("找到了。"),
    ]

    with _client(responses) as client:
        result = run_agent(settings, "珠江新城附近", client=client, now=NOW)

    assert [entry.tool for entry in result.trace] == [
        "resolve_location",
        "search_events",
    ]
    search_result = result.trace[1].result
    assert search_result["center"]["lat"] == pytest.approx(23.1065, abs=1e-6)


def test_agent_answers_location_question_without_tools(settings: Settings) -> None:
    """“我在哪”应该直接用界面定位回答，而不是再去搜活动。"""
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json=_answer("你在番禺区，约 22.938, 113.384。"))

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = run_agent(
            settings,
            "你好，知道现在定位是哪里嘛",
            client=client,
            now=NOW,
            plan_first=True,
            current_location=GeoPoint(22.938, 113.384),
            location_label="番禺区",
        )

    assert result.mode == "agent"
    assert result.trace == ()  # 没有调工具
    assert result.plan == ()  # 闲聊不写计划
    assert len(seen) == 1  # 只发了一次请求（没有计划、也没有重试）
    system_prompt = seen[0]["messages"][0]["content"]
    assert "番禺区" in system_prompt
    assert "22.9380" in system_prompt


def test_agent_seeds_center_from_current_location(settings: Settings) -> None:
    """界面上定位在番禺，模型不传坐标时搜索也必须以番禺为圆心。"""
    responses = [
        _tool_call("search_events", {"radius_km": 2}),
        _answer("这几个都在番禺。"),
    ]

    with _client(responses) as client:
        result = run_agent(
            settings,
            "附近有什么活动",
            client=client,
            now=NOW,
            current_location=GeoPoint(22.938, 113.384),
            location_label="番禺区",
        )

    assert result.trace[0].tool == "search_events"
    center = result.trace[0].result["center"]
    assert center["lat"] == pytest.approx(22.938, abs=1e-6)
    assert center["lng"] == pytest.approx(113.384, abs=1e-6)


def test_agent_chit_chat_is_not_replaced_by_fallback(settings: Settings) -> None:
    """纯闲聊没有工具调用时，不能退回本地搜索管道假装回答。"""
    with _client([_answer("我是 AroundMe 的助手，可以帮你找活动和去处。")]) as client:
        result = run_agent(settings, "你是谁", client=client, now=NOW)

    assert result.mode == "agent"
    assert result.trace == ()
    assert "AroundMe" in result.answer


def test_agent_injects_memory_and_summary(settings: Settings) -> None:
    """长期偏好和旧对话摘要要进系统提示，否则记忆等于没记。"""
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json=_answer("好。"))

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        run_agent(
            settings,
            "这附近有什么",
            client=client,
            now=NOW,
            memory=["兴趣：爵士（提过 2 次）", "常去/常住：番禺区"],
            conversation_summary="用户上周末问过 livehouse，嫌太远。",
        )

    prompt = seen[0]["messages"][0]["content"]
    assert "爵士" in prompt
    assert "番禺区" in prompt
    assert "嫌太远" in prompt
    assert "不要生硬复述" in prompt


def test_agent_emits_tool_events(settings: Settings) -> None:
    events: list[dict] = []
    responses = [
        _tool_call("search_events", {"radius_km": 20}),
        _answer("给你三个活动。"),
    ]

    with _client(responses) as client:
        run_agent(
            settings, "找活动", client=client, now=NOW, on_event=events.append
        )

    tool_events = [event for event in events if event["event"] == "tool"]
    assert len(tool_events) == 1
    assert tool_events[0]["tool"] == "search_events"
    assert tool_events[0]["status"] == "ok"


def test_agent_streams_answer_deltas(settings: Settings) -> None:
    """stream=True 时回答走 SSE，delta 事件里能拿到增量。"""
    queue = [
        _sse_body(
            [
                {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "id": "call-1",
                                        "type": "function",
                                        "function": {
                                            "name": "search_events",
                                            "arguments": '{"radius_km": 20}',
                                        },
                                    }
                                ]
                            }
                        }
                    ]
                }
            ]
        ),
        _sse_body(
            [
                {"choices": [{"delta": {"content": "给"}}]},
                {"choices": [{"delta": {"content": "你"}}]},
            ]
        ),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=queue.pop(0))

    events: list[dict] = []
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = run_agent(
            settings,
            "找活动",
            client=client,
            now=NOW,
            on_event=events.append,
            stream=True,
        )

    deltas = [event["text"] for event in events if event["event"] == "delta"]
    assert deltas == ["给", "你"]
    assert result.answer == "给你"
    assert [entry.tool for entry in result.trace] == ["search_events"]


def test_agent_knows_typed_location_text(settings: Settings) -> None:
    """侧边栏手填的地点也要告诉模型，否则它会以为用户没给任何位置。"""
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json=_answer("好。"))

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        run_agent(
            settings,
            "这附近有什么",
            client=client,
            now=NOW,
            location_text="番禺广场",
        )

    prompt = seen[0]["messages"][0]["content"]
    assert "番禺广场" in prompt
    assert "圆心" in prompt


def test_typed_location_seeds_center_before_tools(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """模型忘了 resolve_location 也不能从城市中心搜：手填地点要提前解析成圆心。"""

    class FakeGeocoder:
        provider = "fake"

        def geocode(self, text: str, *, city: str | None = None) -> GeocodeHit:
            return GeocodeHit(
                point=GeoPoint(22.938, 113.384),
                formatted_address="番禺广场",
                district="番禺区",
            )

    monkeypatch.setattr(
        "app.agent.runner.geocoder_from_settings", lambda _settings: FakeGeocoder()
    )
    responses = [
        _tool_call("find_venues", {"categories": ["美食"], "radius_km": 2}),
        _answer("番禺广场附近这几家。"),
    ]

    with _client(responses) as client:
        result = run_agent(
            settings,
            "附近有什么好吃的",
            client=client,
            now=NOW,
            location_text="番禺广场",
        )

    center = result.trace[0].result["center"]
    assert center["lat"] == pytest.approx(22.938, abs=1e-6)
    assert center["lng"] == pytest.approx(113.384, abs=1e-6)

