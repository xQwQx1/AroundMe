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
    # 测试默认不重试；重试行为由专门的用例覆盖。
    retry_delays=(),
)

RETRY_CONFIG = ChatConfig(
    base_url="http://llm.test/v1",
    model="deepseek-chat",
    api_key="sk-test",
    retry_delays=(0.0, 0.0),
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


def test_retries_without_response_format_when_provider_rejects_it() -> None:
    """部分兼容实现不认 response_format，去掉再试一次应该能成功。"""
    bodies: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        bodies.append(body)
        if "response_format" in body:
            return httpx.Response(400, text="response_format not supported")
        return httpx.Response(
            200, json={"choices": [{"message": {"content": '{"a": 1}'}}]}
        )

    with _client(handler) as client:
        result = chat_json(
            CONFIG, [{"role": "user", "content": "hi"}], client=client
        )

    assert result == {"a": 1}
    assert len(bodies) == 2
    assert "response_format" in bodies[0]
    assert "response_format" not in bodies[1]


def test_does_not_retry_on_non_400_errors() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(500, text="boom")

    with _client(handler) as client:
        with pytest.raises(LlmError, match="500"):
            chat_json(CONFIG, [], client=client)

    assert calls == 1


def test_retries_429_then_succeeds() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls <= 2:
            return httpx.Response(
                429, json={"error": {"code": "1305", "message": "模型过载"}}
            )
        return httpx.Response(
            200, json={"choices": [{"message": {"content": '{"a": 1}'}}]}
        )

    with _client(handler) as client:
        result = chat_json(RETRY_CONFIG, [], client=client)

    assert result == {"a": 1}
    assert calls == 3


def test_429_after_retries_reports_overload() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            429, json={"error": {"code": "1305", "message": "模型过载"}}
        )

    with _client(handler) as client:
        with pytest.raises(LlmError, match="限流"):
            chat_json(RETRY_CONFIG, [], client=client)

    # 第一次 + 两次重试
    assert calls == 3


def test_loads_json_object_strips_code_fence() -> None:
    assert loads_json_object('```json\n{"a": 1}\n```') == {"a": 1}


def test_loads_json_object_finds_object_inside_text() -> None:
    assert loads_json_object('好的，结果如下：{"a": 1} 供参考') == {"a": 1}


def test_loads_json_object_rejects_plain_text() -> None:
    with pytest.raises(LlmError):
        loads_json_object("这里没有 JSON")
