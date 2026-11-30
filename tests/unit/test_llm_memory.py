"""长期记忆抽取：什么时候问模型、怎么解析、什么时候直接放弃。"""

from __future__ import annotations

import json

import httpx

from app.llm.client import ChatConfig
from app.llm.memory import extract_memory, looks_memorable

CONFIG = ChatConfig(base_url="https://api.example.com/v1", model="m", api_key="k")


def _client(content: str) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"choices": [{"message": {"content": content}}]}
        )

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_gate_skips_plain_chat() -> None:
    assert not looks_memorable("你好")
    assert not looks_memorable("帮我找周末的演出")
    assert looks_memorable("我住在番禺，喜欢爵士")


def test_extract_parses_facts() -> None:
    body = json.dumps(
        {
            "facts": [
                {"kind": "interest", "value": "爵士"},
                {"kind": "budget", "value": "150"},
            ]
        },
        ensure_ascii=False,
    )
    with _client(body) as client:
        facts = extract_memory("我喜欢爵士，预算 150", llm_config=CONFIG, client=client)

    assert [(fact.kind, fact.value) for fact in facts] == [
        ("interest", "爵士"),
        ("budget", "150"),
    ]


def test_extract_dedupes_same_fact() -> None:
    body = json.dumps(
        {
            "facts": [
                {"kind": "interest", "value": "爵士"},
                {"kind": "interest", "value": " 爵士 "},
            ]
        },
        ensure_ascii=False,
    )
    with _client(body) as client:
        facts = extract_memory("我喜欢爵士", llm_config=CONFIG, client=client)

    assert len(facts) == 1


def test_extract_rejects_unknown_kind() -> None:
    body = json.dumps({"facts": [{"kind": "mood", "value": "开心"}]})
    with _client(body) as client:
        assert extract_memory("我喜欢爵士", llm_config=CONFIG, client=client) == ()


def test_extract_without_llm_returns_empty() -> None:
    assert extract_memory("我喜欢爵士", llm_config=None, client=None) == ()


def test_extract_survives_http_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="boom")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert extract_memory("我喜欢爵士", llm_config=CONFIG, client=client) == ()


def test_extract_does_not_call_llm_for_chit_chat() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert extract_memory("你好", llm_config=CONFIG, client=client) == ()

    assert calls == []
