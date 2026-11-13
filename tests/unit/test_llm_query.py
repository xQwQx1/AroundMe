from __future__ import annotations

import json

import httpx
import pytest

from app.llm import cache
from app.llm.client import ChatConfig
from app.llm.query import parse_query_text
from app.llm.rules import parse_with_rules

TAGS = ("爵士", "音乐", "展览", "咖啡", "跑步", "亲子", "免费")
CONFIG = ChatConfig(base_url="http://llm.test/v1", model="test-model", api_key="k")


@pytest.fixture(autouse=True)
def _clear_cache():
    cache.clear()
    yield
    cache.clear()


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def _reply(payload: dict) -> httpx.Response:
    return httpx.Response(
        200,
        json={"choices": [{"message": {"content": json.dumps(payload, ensure_ascii=False)}}]},
    )


# ---------- 规则解析 ----------


def test_rules_extract_budget_and_days() -> None:
    query = parse_with_rules("周末想听音乐，预算100以内", tags=TAGS)

    assert query.interests == ["音乐"]
    assert query.budget_max_yuan == 100
    assert query.days == 7


def test_rules_treat_free_as_zero_budget() -> None:
    query = parse_with_rules("有没有免费的活动", tags=TAGS)

    assert query.budget_max_yuan == 0
    # “免费”是筛选条件，不该被当成兴趣标签。
    assert "免费" not in query.interests


def test_rules_do_not_treat_weekend_as_interest() -> None:
    # “周末”在标签库里有，但它是时间词，应该只影响 days。
    query = parse_with_rules("这周末想听点爵士", tags=(*TAGS, "周末"))

    assert query.days == 7
    assert query.interests == ["爵士"]


def test_rules_extract_radius() -> None:
    assert parse_with_rules("5公里以内", tags=TAGS).radius_km == 5.0
    assert parse_with_rules("附近有什么好玩的", tags=TAGS).radius_km == 3.0


def test_rules_map_synonyms_to_known_tags() -> None:
    assert parse_with_rules("想去看展", tags=TAGS).interests == ["展览"]


def test_rules_return_empty_for_vague_text() -> None:
    assert parse_with_rules("随便看看", tags=TAGS).is_empty()


# ---------- LLM 解析 ----------


def test_llm_result_is_used_when_valid() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert "可用兴趣标签" in body["messages"][0]["content"]
        return _reply(
            {
                "interests": ["音乐"],
                "radius_km": 8,
                "budget_max_yuan": 100,
                "days": 7,
            }
        )

    with _client(handler) as client:
        result = parse_query_text(
            "这周末想听点音乐，预算 100 以内，8 公里内",
            tags=TAGS,
            llm_config=CONFIG,
            client=client,
        )

    assert result.source == "llm"
    assert result.query.interests == ["音乐"]
    assert result.query.radius_km == 8
    assert result.warnings == ()


def test_llm_failure_falls_back_to_rules() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="boom")

    with _client(handler) as client:
        result = parse_query_text(
            "周末想听音乐，预算100以内",
            tags=TAGS,
            llm_config=CONFIG,
            client=client,
        )

    assert result.source == "rules"
    assert result.query.budget_max_yuan == 100
    assert result.warnings


def test_llm_invalid_json_falls_back_to_rules() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "不是 JSON"}}]}
        )

    with _client(handler) as client:
        result = parse_query_text(
            "预算100", tags=TAGS, llm_config=CONFIG, client=client
        )

    assert result.source == "rules"
    assert result.query.budget_max_yuan == 100


def test_llm_out_of_range_value_falls_back_to_rules() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _reply({"radius_km": 999})

    with _client(handler) as client:
        result = parse_query_text(
            "预算100", tags=TAGS, llm_config=CONFIG, client=client
        )

    assert result.source == "rules"
    assert result.query.radius_km is None


def test_llm_unknown_tag_is_dropped_with_warning() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _reply({"interests": ["爵士乐", "音乐"]})

    with _client(handler) as client:
        result = parse_query_text(
            "想听爵士乐", tags=TAGS, llm_config=CONFIG, client=client
        )

    assert result.source == "llm"
    assert result.query.interests == ["音乐"]
    assert any("爵士乐" in warning for warning in result.warnings)


def test_llm_empty_result_falls_back_to_rules() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _reply({})

    with _client(handler) as client:
        result = parse_query_text(
            "预算100", tags=TAGS, llm_config=CONFIG, client=client
        )

    assert result.source == "rules"
    assert result.query.budget_max_yuan == 100


def test_llm_filter_tag_is_dropped() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _reply({"interests": ["周末", "音乐"]})

    with _client(handler) as client:
        result = parse_query_text(
            "周末听音乐", tags=(*TAGS, "周末"), llm_config=CONFIG, client=client
        )

    assert result.query.interests == ["音乐"]


def test_llm_result_is_cached() -> None:
    calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        return _reply({"interests": ["音乐"]})

    with _client(handler) as client:
        parse_query_text("听音乐", tags=TAGS, llm_config=CONFIG, client=client)
        parse_query_text("听音乐", tags=TAGS, llm_config=CONFIG, client=client)

    assert calls["count"] == 1
