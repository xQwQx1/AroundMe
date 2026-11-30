"""从用户这句话里抽取“值得长期记住的偏好”。

只在句子里出现强信号（我喜欢、我住、预算、不吃……）时才调用模型，
不是每句话都调：闲聊不该产生记忆，也不该多花一次请求。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from app.llm.client import ChatConfig, chat_json
from app.llm.errors import LlmError

# 出现这些词才值得让模型判断一次。宁少勿多：误抽的记忆比没有记忆更烦人。
MEMORY_HINTS = (
    "我喜欢",
    "我爱",
    "我住",
    "我家",
    "我在",
    "常住",
    "预算",
    "别太远",
    "不要太远",
    "想吃",
    "想找",
    "平时",
    "周末一般",
    "讨厌",
    "不喜欢",
    "不吃",
    "素食",
    "带孩子",
    "带娃",
    "老人",
    "无障碍",
    "我是",
)

MEMORY_PROMPT = """你是 AroundMe 的记忆整理助手。从用户这一句话里，抽取值得长期记住的偏好。
只输出一个 JSON 对象：{"facts": [{"kind": "...", "value": "..."}]}

kind 只能是：
- interest：兴趣标签，用 2-6 个字的短标签（如 爵士、展览、徒步、亲子）
- area：常去或常住的区域（广州的区名，如 番禺区、天河区；不确定就写地点名）
- budget：预算上限，只写数字（单位元，如 "150"）
- habit：出行/时间习惯，一句话（如 周末下午出门、喜欢步行）
- note：其他值得记住的一句事实（如 带一个三岁小孩）

规则：
1. 只抽用户明确说过的，不要推测、不要补全。
2. 一句话最多 3 条；没有值得记的就返回 {"facts": []}。
3. 不要抽“想找什么活动”这种一次性的诉求（那不是长期偏好）。
4. 中文，简洁，不要解释。
"""


class MemoryFact(BaseModel):
    kind: Literal["interest", "area", "budget", "habit", "note"]
    value: str = Field(min_length=1, max_length=40)


class MemoryFacts(BaseModel):
    facts: list[MemoryFact] = Field(default_factory=list, max_length=3)


def looks_memorable(text: str) -> bool:
    """粗筛：没有强信号就不花这次模型调用。"""
    return any(hint in text for hint in MEMORY_HINTS)


def extract_memory(
    text: str,
    *,
    llm_config: ChatConfig | None,
    client=None,
) -> tuple[MemoryFact, ...]:
    """抽取长期偏好；失败或没配模型时返回空元组（记忆是加分项，不能挡主流程）。"""
    if llm_config is None or not text.strip() or not looks_memorable(text):
        return ()

    try:
        raw = chat_json(
            llm_config,
            [
                {"role": "system", "content": MEMORY_PROMPT},
                {"role": "user", "content": text[:500]},
            ],
            client=client,
        )
    except LlmError:
        return ()

    try:
        parsed = MemoryFacts.model_validate({"facts": raw.get("facts") or []})
    except ValidationError:
        return ()

    return _dedupe(parsed.facts)


def _dedupe(facts: list[MemoryFact]) -> tuple[MemoryFact, ...]:
    seen: set[tuple[str, str]] = set()
    unique: list[MemoryFact] = []
    for fact in facts:
        value = fact.value.strip()
        if not value:
            continue
        key = (fact.kind, value)
        if key in seen:
            continue
        seen.add(key)
        unique.append(MemoryFact(kind=fact.kind, value=value))
    return tuple(unique)
