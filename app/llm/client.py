"""LLM 网关：只调用 OpenAI 兼容协议的 /chat/completions。

为什么不用 openai SDK：我们只需要一个 POST，
自己写能把请求体、超时、错误分类都看清楚，也少一个依赖。
以后要换供应商，只要它兼容这套协议就不用改代码。
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass
from typing import Any, Callable

import httpx

from app.llm.errors import LlmError

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ChatConfig:
    """调用一次对话模型需要的信息。密钥只放在配置里，不写日志。"""

    base_url: str
    model: str
    api_key: str
    timeout: float = 30.0
    temperature: float = 0.0
    # 429（限流/过载）时的重试间隔。免费模型很容易撞上，给两次机会。
    retry_delays: tuple[float, ...] = (1.0, 2.0)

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
        response = _post(config, url, payload, headers, client)
        if response.status_code == 400 and "response_format" in payload:
            # 有些兼容实现（本地 Ollama、部分厂商旧版本）不认 response_format，
            # 去掉它重试一次：JSON 约束退化为提示词 + 解析兜底。
            retry_payload = {
                key: value
                for key, value in payload.items()
                if key != "response_format"
            }
            retry = _post(config, url, retry_payload, headers, client)
            if retry.status_code == 200:
                response = retry

        # 429 是免费档的常态：按配置的间隔重试，避免一次抖动就降级。
        for delay in config.retry_delays:
            if response.status_code != 429:
                break
            wait = _retry_after(response, delay)
            logger.warning(
                "llm 429 model=%s retry_in=%.1fs", config.model, wait
            )
            time.sleep(wait)
            response = _post(config, url, payload, headers, client)
    except httpx.HTTPError as exc:
        logger.error("llm request failed model=%s: %s", config.model, exc)
        raise LlmError(f"请求 LLM 失败：{exc}") from exc

    if response.status_code == 429:
        # 智谱免费档常见 1305 “该模型当前访问量过大”，重试过仍失败才到这里。
        logger.error("llm overloaded after retries model=%s", config.model)
        raise LlmError(
            "LLM 限流或过载（429），稍后再试或换一个模型："
            f"{_short(response.text)}"
        )

    if response.status_code != 200:
        # 这里只放响应正文摘要，绝不把 Authorization 头写进错误信息。
        logger.error(
            "llm http %d model=%s body=%s",
            response.status_code,
            config.model,
            _short(response.text),
        )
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


def stream_completion(
    config: ChatConfig,
    messages: list[dict[str, Any]],
    *,
    tools: list[dict[str, Any]] | None = None,
    on_delta: Callable[[str], None] | None = None,
    client: httpx.Client | None = None,
) -> ChatReply:
    """流式调用：边收 token 边回调 on_delta，最后返回和 chat_completion 一样的 ChatReply。

    为什么要自己解析 SSE：项目不引 SDK，只依赖 httpx；
    而且 Agent 需要把 tool_calls 的增量拼回完整的调用结构，
    这段逻辑必须看得见、能被单测覆盖。

    注意：流式请求不做 429 重试（已经开始输出的流不好回滚），
    只对“还没收到任何内容就 429”的情况重试。
    """
    url = f"{config.base_url.rstrip('/')}/chat/completions"
    payload: dict[str, Any] = {
        "model": config.model,
        "messages": messages,
        "temperature": config.temperature,
        "stream": True,
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"

    headers = {"Authorization": f"Bearer {config.api_key}"}
    delays = list(config.retry_delays)
    owned = httpx.Client(timeout=config.timeout) if client is None else None
    active = client or owned

    try:
        while True:
            try:
                request = active.build_request(
                    "POST", url, json=payload, headers=headers
                )
                response = active.send(request, stream=True)
                try:
                    if response.status_code == 429 and delays and not on_delta:
                        time.sleep(_retry_after(response, delays.pop(0)))
                        continue
                    if response.status_code != 200:
                        body = response.read().decode("utf-8", errors="replace")
                        raise LlmError(
                            f"LLM 返回 {response.status_code}：{_short(body)}"
                        )
                    return _consume_stream(response, on_delta=on_delta)
                finally:
                    response.close()
            except httpx.HTTPError as exc:
                raise LlmError(f"请求 LLM 失败：{exc}") from exc
    finally:
        if owned is not None:
            owned.close()


def _consume_stream(
    response: httpx.Response, *, on_delta: Callable[[str], None] | None
) -> ChatReply:
    """把 SSE 增量拼成一条完整的 assistant 消息（含 tool_calls）。"""
    content = ""
    tool_calls: dict[int, dict[str, Any]] = {}

    for raw in response.iter_lines():
        line = raw.strip()
        if not line or not line.startswith("data:"):
            continue
        data = line[len("data:") :].strip()
        if data == "[DONE]":
            break
        try:
            chunk = json.loads(data)
        except json.JSONDecodeError:
            continue

        choices = chunk.get("choices") or []
        if not choices:
            continue
        delta = choices[0].get("delta") or {}

        text = delta.get("content")
        if text:
            content += text
            if on_delta is not None:
                on_delta(text)

        for part in delta.get("tool_calls") or []:
            index = int(part.get("index") or 0)
            slot = tool_calls.setdefault(
                index,
                {"id": None, "type": "function", "function": {"name": "", "arguments": ""}},
            )
            if part.get("id"):
                slot["id"] = part["id"]
            function = part.get("function") or {}
            if function.get("name"):
                slot["function"]["name"] += function["name"]
            if function.get("arguments"):
                slot["function"]["arguments"] += function["arguments"]

    message: dict[str, Any] = {"role": "assistant", "content": content or None}
    if tool_calls:
        message["tool_calls"] = [tool_calls[index] for index in sorted(tool_calls)]
        # 有工具调用时，正常实现会把 content 置空；这里保持原样，交给上层判断。
        if not content:
            message["content"] = None

    return ChatReply(message=message)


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


def _post(
    config: ChatConfig,
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str],
    client: httpx.Client | None,
) -> httpx.Response:
    if client is not None:
        return client.post(url, json=payload, headers=headers)
    with httpx.Client(timeout=config.timeout) as owned_client:
        return owned_client.post(url, json=payload, headers=headers)


def _retry_after(response: httpx.Response, default: float) -> float:
    """优先听服务端的 Retry-After，但别等太久（最多 10 秒）。"""
    raw = response.headers.get("retry-after")
    if raw:
        try:
            return min(max(float(raw), 0.0), 10.0)
        except ValueError:
            pass
    return default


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
