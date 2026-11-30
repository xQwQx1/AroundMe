from __future__ import annotations

import json
from dataclasses import dataclass, field

import httpx

from app.agent.critic import Revision, detect_shortfalls, plan_revision
from app.llm.client import ChatConfig

CONFIG = ChatConfig(base_url="https://api.deepseek.com/v1", model="m", api_key="k")


@dataclass
class FakeCall:
    tool: str
    status: str = "ok"
    result: dict = field(default_factory=dict)


def test_shortfall_for_empty_search() -> None:
    assert detect_shortfalls([FakeCall("search_events", result={"count": 0})]) == (
        "活动搜索 0 条",
    )


def test_no_shortfall_when_results_exist() -> None:
    assert detect_shortfalls([FakeCall("search_events", result={"count": 3})]) == ()


def test_shortfall_when_all_queries_failed() -> None:
    calls = [
        FakeCall("find_venues", status="error", result={"error": "boom"}),
        FakeCall("search_events", status="error", result={"error": "boom"}),
    ]
    shortfalls = detect_shortfalls(calls)
    assert len(shortfalls) == 1
    assert shortfalls[0].startswith("查询工具全部失败")


def test_partial_failure_is_not_a_shortfall() -> None:
    calls = [
        FakeCall("search_events", status="error", result={"error": "boom"}),
        FakeCall("find_venues", result={"count": 2}),
    ]
    assert detect_shortfalls(calls) == ()


def test_non_recall_tools_are_ignored() -> None:
    calls = [
        FakeCall("list_tags", result={"count": 0}),
        FakeCall("plan_route", result={"distance_km": 3.2}),
        FakeCall("get_event_detail", result={"id": "x"}),
    ]
    assert detect_shortfalls(calls) == ()


def test_no_calls_means_no_shortfall() -> None:
    assert detect_shortfalls([]) == ()


def _client(payload) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        if isinstance(payload, httpx.Response):
            return payload
        return httpx.Response(200, json=payload)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_plan_revision_parses_model_json() -> None:
    body = {
        "choices": [
            {
                "message": {
                    "content": json.dumps(
                        {
                            "retry": True,
                            "hint": "放大半径到 10 公里",
                            "steps": ["radius_km=10", "换 find_venues"],
                            "ignored": 1,
                        },
                        ensure_ascii=False,
                    )
                }
            }
        ]
    }

    with _client(body) as client:
        revision = plan_revision(
            question="附近有什么活动",
            shortfalls=["活动搜索 0 条"],
            trace=[FakeCall("search_events", result={"count": 0})],
            draft="没找到",
            llm_config=CONFIG,
            client=client,
        )

    assert revision == Revision(
        retry=True, hint="放大半径到 10 公里", steps=["radius_km=10", "换 find_venues"]
    )


def test_plan_revision_caps_steps() -> None:
    body = {
        "choices": [
            {
                "message": {
                    "content": json.dumps(
                        {"retry": True, "hint": "h", "steps": ["a", "b", "c", "d"]}
                    )
                }
            }
        ]
    }

    with _client(body) as client:
        revision = plan_revision(
            question="q", shortfalls=[], trace=[], llm_config=CONFIG, client=client
        )

    assert revision is not None
    assert revision.steps == ["a", "b", "c"]


def test_plan_revision_returns_none_on_http_error() -> None:
    with _client(httpx.Response(500, text="boom")) as client:
        assert (
            plan_revision(
                question="q", shortfalls=[], trace=[], llm_config=CONFIG, client=client
            )
            is None
        )


def test_plan_revision_returns_none_on_bad_json() -> None:
    body = {"choices": [{"message": {"content": "不是 JSON"}}]}
    with _client(body) as client:
        assert (
            plan_revision(
                question="q", shortfalls=[], trace=[], llm_config=CONFIG, client=client
            )
            is None
        )


def test_plan_revision_without_llm() -> None:
    assert (
        plan_revision(
            question="q", shortfalls=[], trace=[], llm_config=None, client=None
        )
        is None
    )
