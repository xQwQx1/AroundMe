from __future__ import annotations

import json

import httpx

from app.llm.client import ChatConfig
from app.llm.research import expand_query, judge_candidates

CONFIG = ChatConfig(base_url="http://llm.test/v1", model="test-model", api_key="k")
TAGS = ("爵士", "音乐", "展览", "亲子")


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def _reply(payload: dict) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [
                {"message": {"content": json.dumps(payload, ensure_ascii=False)}}
            ]
        },
    )


def test_expand_query_keeps_only_known_tags() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _reply(
            {
                "keywords": ["爵士", "livehouse", "  "],
                "interests": ["音乐", "不存在的标签"],
                "reason": "想听现场",
            }
        )

    with _client(handler) as client:
        plan, warnings = expand_query(
            "周末想听点现场音乐", tags=TAGS, llm_config=CONFIG, client=client
        )

    assert plan.keywords == ["爵士", "livehouse"]
    assert plan.interests == ["音乐"]
    assert warnings == ()


def test_expand_query_falls_back_on_bad_json() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "不是 JSON"}}]}
        )

    with _client(handler) as client:
        plan, warnings = expand_query(
            "想听音乐", tags=TAGS, llm_config=CONFIG, client=client
        )

    assert plan.keywords == []
    assert warnings and "扩展失败" in warnings[0]


def test_expand_query_is_noop_without_config() -> None:
    plan, warnings = expand_query("想听音乐", tags=TAGS, llm_config=None)

    assert plan.keywords == []
    assert warnings == ()


def test_judge_candidates_maps_ids_and_ignores_unknown() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _reply(
            {
                "judgments": [
                    {
                        "id": "e1",
                        "relevance": 0.9,
                        "verdict": "recommend",
                        "reason": "就是用户要的",
                    },
                    {
                        "id": "unknown",
                        "relevance": 0.5,
                        "verdict": "maybe",
                        "reason": "不在候选里",
                    },
                ]
            }
        )

    candidates = [
        {"id": "e1", "title": "爵士夜", "start_at": "2026-11-20T20:00:00+08:00"},
        {"id": "e2", "title": "展览", "start_at": "2026-11-21T10:00:00+08:00"},
    ]
    with _client(handler) as client:
        judgments, warnings = judge_candidates(
            "想听爵士", candidates, llm_config=CONFIG, client=client
        )

    assert set(judgments) == {"e1"}
    assert judgments["e1"].verdict == "recommend"
    assert warnings  # e2 没拿到评判，要提示


def test_judge_candidates_skips_without_config() -> None:
    judgments, warnings = judge_candidates(
        "想听爵士", [{"id": "e1"}], llm_config=None
    )

    assert judgments == {}
    assert warnings == ()
