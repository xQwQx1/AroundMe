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


def chat_json(
    config: ChatConfig,
    messages: list[dict[str, str]],
    *,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """发一次对话请求，把回复解析成 JSON 对象。

    temperature=0 和 response_format=json_object 都是为了“少发挥、输出稳定”。
    """
    url = f"{config.base_url.rstrip('/')}/chat/completions"
    payload = {
        "model": config.model,
        "messages": messages,
        "temperature": config.temperature,
        "response_format": {"type": "json_object"},
    }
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

    content = _extract_content(data)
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


def _extract_content(data: Any) -> str:
    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise LlmError("LLM 响应缺少 choices[0].message.content") from exc

    if not isinstance(content, str) or not content.strip():
        raise LlmError("LLM 返回的内容为空")
    return content


def _short(text: str, limit: int = 200) -> str:
    text = " ".join(text.split())
    return text[:limit] + ("…" if len(text) > limit else "")
