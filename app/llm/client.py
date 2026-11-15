"""LLM 网关：只调用 OpenAI 兼容协议的 /chat/completions。

为什么不用 openai SDK：我们只需要一个 POST，
自己写能把请求体、超时、错误分类都看清楚，也少一个依赖。
以后要换供应商，只要它兼容这套协议就不用改代码。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

import httpx

from app.llm.errors import LlmError


@dataclass(frozen=True)
class ChatConfig:
    """调用一次对话模型需要的信息。密钥只放在配置里，不写日志。"""

    base_url: str
    model: str
    api_key: str
    timeout: float = 30.0
    temperature: float = 0.0

    def __post_init__(self) -> None:
        if not self.base_url.strip():
            raise ValueError("base_url 不能为空")
        if not self.model.strip():
            raise ValueError("model 不能为空")
        if not self.api_key.strip():
            raise ValueError("api_key 不能为空")


@dataclass(frozen=True)
class ChatReply:
    """一次对话回复。message 保留原始结构，方便多轮工具调用原样回填。"""

    message: dict[str, Any]
    prompt_tokens: int = 0
    completion_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


def chat_completion(
    config: ChatConfig,
    messages: list[dict[str, Any]],
    *,
    tools: list[dict[str, Any]] | None = None,
    client: httpx.Client | None = None,
) -> ChatReply:
    """发一次对话请求，返回 assistant 消息和 token 用量。

    - 不传 tools：要求模型返回 JSON 对象（解析查询、抽取活动用）。
    - 传 tools：走标准 function calling（Agent 用），不加 response_format，
      因为多数兼容实现不允许两者同时出现。
    """
    url = f"{config.base_url.rstrip('/')}/chat/completions"
    payload: dict[str, Any] = {
        "model": config.model,
        "messages": messages,
        "temperature": config.temperature,
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
    else:
        payload["response_format"] = {"type": "json_object"}

    headers = {"Authorization": f"Bearer {config.api_key}"}

    try:
        if client is not None:
            response = client.post(url, json=payload, headers=headers)
        else:
            with httpx.Client(timeout=config.timeout) as owned_client:
                response = owned_client.post(url, json=payload, headers=headers)
    except httpx.HTTPError as exc:
        raise LlmError(f"请求 LLM 失败：{exc}") from exc

    if response.status_code != 200:
        # 这里只放响应正文摘要，绝不把 Authorization 头写进错误信息。
        raise LlmError(
            f"LLM 返回 {response.status_code}：{_short(response.text)}"
        )

    try:
        data = response.json()
    except ValueError as exc:
        raise LlmError("LLM 返回的不是 JSON") from exc

    message = _extract_message(data)
    usage = data.get("usage") if isinstance(data, dict) else None
    prompt_tokens = 0
    completion_tokens = 0
    if isinstance(usage, dict):
        prompt_tokens = int(usage.get("prompt_tokens") or 0)
        completion_tokens = int(usage.get("completion_tokens") or 0)

    return ChatReply(
        message=message,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
    )


def chat_json(
    config: ChatConfig,
    messages: list[dict[str, str]],
    *,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """发一次对话请求，把回复解析成 JSON 对象。"""
    reply = chat_completion(config, messages, client=client)
    content = reply.message.get("content")
    if not isinstance(content, str) or not content.strip():
        raise LlmError("LLM 返回的内容为空")
    return loads_json_object(content)


def loads_json_object(raw: str) -> dict[str, Any]:
    """从模型回复里取出 JSON 对象。

    模型偶尔会套一层 ```json 代码块，或者在前后加一句话，
    所以先去掉围栏，再截取第一个 { 到最后一个 }。
    """
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)

    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end <= start:
        raise LlmError(f"LLM 没有返回 JSON 对象：{_short(raw)}")

    try:
        payload = json.loads(text[start : end + 1])
    except json.JSONDecodeError as exc:
        raise LlmError(f"LLM 返回的 JSON 无法解析：{exc}") from exc

    if not isinstance(payload, dict):
        raise LlmError("LLM 返回的 JSON 不是对象")
    return payload


def _extract_message(data: Any) -> dict[str, Any]:
    try:
        message = data["choices"][0]["message"]
    except (KeyError, IndexError, TypeError) as exc:
        raise LlmError("LLM 响应缺少 choices[0].message") from exc

    if not isinstance(message, dict):
        raise LlmError("LLM 响应的 message 不是对象")
    return message


def _short(text: str, limit: int = 200) -> str:
    text = " ".join(text.split())
    return text[:limit] + ("…" if len(text) > limit else "")
