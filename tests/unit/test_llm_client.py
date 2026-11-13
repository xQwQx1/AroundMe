from __future__ import annotations

import json

import httpx
import pytest

from app.llm.client import ChatConfig, chat_json, loads_json_object
from app.llm.errors import LlmError

CONFIG = ChatConfig(
    base_url="http://llm.test/v1",
    model="deepseek-chat",
    api_key="sk-test",
)


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_chat_json_sends_expected_request() -> None:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer sk-test"
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200, json={"choices": [{"message": {"content": '{"a": 1}'}}]}
        )

    with _client(handler) as client:
        result = chat_json(
            CONFIG, [{"role": "user", "content": "hi"}], client=client
        )

    assert result == {"a": 1}
    body = captured["body"]
    assert body["model"] == "deepseek-chat"
    assert body["temperature"] == 0
    assert body["response_format"] == {"type": "json_object"}
    assert body["messages"] == [{"role": "user", "content": "hi"}]


def test_chat_json_raises_on_http_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, text="rate limited")

    with _client(handler) as client:
        with pytest.raises(LlmError, match="429"):
            chat_json(CONFIG, [], client=client)


def test_chat_json_raises_without_choices() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": []})

    with _client(handler) as client:
        with pytest.raises(LlmError, match="choices"):
            chat_json(CONFIG, [], client=client)


def test_chat_json_does_not_leak_api_key_in_errors() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text="invalid api key")

    with _client(handler) as client:
        with pytest.raises(LlmError) as exc:
            chat_json(CONFIG, [], client=client)

    assert "sk-test" not in str(exc.value)


def test_loads_json_object_strips_code_fence() -> None:
    assert loads_json_object('```json\n{"a": 1}\n```') == {"a": 1}


def test_loads_json_object_finds_object_inside_text() -> None:
    assert loads_json_object('好的，结果如下：{"a": 1} 供参考') == {"a": 1}


def test_loads_json_object_rejects_plain_text() -> None:
    with pytest.raises(LlmError):
        loads_json_object("这里没有 JSON")
