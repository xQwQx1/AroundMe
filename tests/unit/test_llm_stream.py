"""SSE 解析：文本增量、tool_calls 聚合、错误处理。"""

from __future__ import annotations

import json

import httpx
import pytest

from app.llm.client import ChatConfig, stream_completion
from app.llm.errors import LlmError

CONFIG = ChatConfig(
    base_url="https://api.example.com/v1",
    model="m",
    api_key="k",
    retry_delays=(),
)


def _chunk(delta: dict) -> dict:
    return {"choices": [{"delta": delta, "finish_reason": None}]}


def _body(chunks: list[dict]) -> bytes:
    lines = [f"data: {json.dumps(chunk, ensure_ascii=False)}" for chunk in chunks]
    lines.append("data: [DONE]")
    return ("\n\n".join(lines) + "\n\n").encode("utf-8")


def _client(body: bytes, status: int = 200) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, content=body)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_stream_accumulates_text_and_calls_on_delta() -> None:
    deltas: list[str] = []
    body = _body([_chunk({"role": "assistant"}), _chunk({"content": "你"}), _chunk({"content": "好"})])

    with _client(body) as client:
        reply = stream_completion(
            CONFIG,
            [{"role": "user", "content": "hi"}],
            on_delta=deltas.append,
            client=client,
        )

    assert reply.message["content"] == "你好"
    assert deltas == ["你", "好"]
    assert "tool_calls" not in reply.message


def test_stream_aggregates_tool_call_fragments() -> None:
    body = _body(
        [
            _chunk(
                {
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "call_1",
                            "type": "function",
                            "function": {"name": "search_events", "arguments": '{"radius'},
                        }
                    ]
                }
            ),
            _chunk(
                {
                    "tool_calls": [
                        {"index": 0, "function": {"arguments": '_km": 2}'}}
                    ]
                }
            ),
        ]
    )

    with _client(body) as client:
        reply = stream_completion(
            CONFIG, [{"role": "user", "content": "hi"}], client=client
        )

    calls = reply.message["tool_calls"]
    assert len(calls) == 1
    assert calls[0]["id"] == "call_1"
    assert calls[0]["function"]["name"] == "search_events"
    assert json.loads(calls[0]["function"]["arguments"]) == {"radius_km": 2}
    assert reply.message["content"] is None


def test_stream_sends_stream_flag_and_tools() -> None:
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        return httpx.Response(200, content=_body([_chunk({"content": "ok"})]))

    tools = [{"type": "function", "function": {"name": "x"}}]
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        stream_completion(
            CONFIG, [{"role": "user", "content": "hi"}], tools=tools, client=client
        )

    assert seen["stream"] is True
    assert seen["tools"] == tools
    assert seen["tool_choice"] == "auto"


def test_stream_raises_on_http_error() -> None:
    with _client(b'{"error": "boom"}', status=500) as client:
        with pytest.raises(LlmError, match="500"):
            stream_completion(
                CONFIG, [{"role": "user", "content": "hi"}], client=client
            )


def test_stream_ignores_garbage_lines() -> None:
    body = b'event: ping\n\ndata: not-json\n\ndata: {"choices":[{"delta":{"content":"ok"}}]}\n\n'
    with _client(body) as client:
        reply = stream_completion(
            CONFIG, [{"role": "user", "content": "hi"}], client=client
        )

    assert reply.message["content"] == "ok"
