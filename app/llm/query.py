"""查询解析：自由文本 → 结构化搜索条件。

流程：
1. 先用规则算一份兜底结果（永远有结果，不依赖外部服务）。
2. 有 LLM 配置就再问一次模型，输出必须过 Pydantic 校验。
3. 模型失败、超时、格式不对、字段越界 → 用回规则结果，并留下原因。
4. 模型什么都没提取出来 → 也退回规则，避免“越用越差”。
"""

from __future__ import annotations

from collections.abc import Sequence

from pydantic import ValidationError

from app.llm import cache
from app.llm.client import ChatConfig, chat_json
from app.llm.errors import LlmError
from app.llm.prompts import build_query_messages
from app.llm.rules import FILTER_TAGS, SYNONYMS, parse_with_rules
from app.llm.schema import ParsedQuery, ParseResult

_ALLOWED_FIELDS = ("interests", "radius_km", "budget_max_yuan", "days", "lat", "lng")


def parse_query_text(
    text: str,
    *,
    tags: Sequence[str] = (),
    llm_config: ChatConfig | None = None,
    client=None,
) -> ParseResult:
    cleaned = text.strip()
    if not cleaned:
        raise ValueError("文本不能为空")

    fallback = parse_with_rules(cleaned, tags=tags)
    if llm_config is None:
        return ParseResult(source="rules", query=fallback)

    key = cache.make_key(cleaned, tags, llm_config.model)
    cached = cache.get(key)
    if cached is not None:
        return cached

    try:
        raw = chat_json(
            llm_config,
            build_query_messages(cleaned, tags),
            client=client,
        )
        query, warnings = _validate(raw, tags)
    except LlmError as exc:
        return ParseResult(
            source="rules",
            query=fallback,
            warnings=(f"LLM 调用失败，已退回规则解析：{exc}",),
        )
    except ValidationError:
        return ParseResult(
            source="rules",
            query=fallback,
            warnings=("LLM 返回的条件不合法，已退回规则解析",),
        )

    if query.is_empty():
        return ParseResult(
            source="rules",
            query=fallback,
            warnings=("LLM 没有提取到任何条件，已用规则解析",),
        )

    result = ParseResult(source="llm", query=query, warnings=warnings)
    cache.put(key, result)
    return result


def _validate(
    raw: dict, tags: Sequence[str]
) -> tuple[ParsedQuery, tuple[str, ...]]:
    """只取认识的字段，丢掉 null，再交给 Pydantic 校验范围。"""
    data = {
        name: raw[name]
        for name in _ALLOWED_FIELDS
        if name in raw and raw[name] is not None
    }
    query = ParsedQuery.model_validate(data)

    if not tags:
        # 标签库为空时不做过滤，免得把所有兴趣都丢掉。
        return query.model_copy(update={"interests": query.interests[:5]}), ()

    kept: list[str] = []
    dropped: list[str] = []
    for value in query.interests:
        tag = _canonical_tag(value, tags)
        if tag is None:
            dropped.append(value)
        elif tag in FILTER_TAGS:
            # 模型有时会把“周末”“免费”当兴趣，这里再拦一道。
            continue
        elif tag not in kept:
            kept.append(tag)

    warnings: list[str] = []
    if dropped:
        warnings.append("忽略了无法识别的兴趣：" + "、".join(dropped))

    return query.model_copy(update={"interests": kept[:5]}), tuple(warnings)


def _canonical_tag(value: str, tags: Sequence[str]) -> str | None:
    if value in tags:
        return value

    mapped = SYNONYMS.get(value)
    if mapped is not None and mapped in tags:
        return mapped
    return None
