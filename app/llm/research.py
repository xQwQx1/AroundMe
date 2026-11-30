"""研究模式的两步 LLM 调用：先扩词，再逐条评判。

为什么要分两步：
- 扩词只负责“把用户的话变成更多可检索的词”，不碰数据，错了代价小；
- 评判只在候选集上做，模型看到的是真实字段，不容易编造。

两步都可以失败：扩词失败就只用原始条件，评判失败就按原排序返回。
"""

from __future__ import annotations

from collections.abc import Sequence

from pydantic import ValidationError

from app.llm.client import ChatConfig, chat_json
from app.llm.errors import LlmError
from app.llm.prompts import build_expand_messages, build_judge_messages
from app.llm.schema import Judgment, JudgmentBatch, ResearchPlan

MAX_JUDGE_CANDIDATES = 12


def expand_query(
    text: str,
    *,
    tags: Sequence[str] = (),
    llm_config: ChatConfig | None,
    client=None,
) -> tuple[ResearchPlan, tuple[str, ...]]:
    """把一句话扩展成检索词。失败时返回空计划 + 一条警告。"""
    if llm_config is None:
        return ResearchPlan(), ()

    try:
        raw = chat_json(
            llm_config, build_expand_messages(text, tags), client=client
        )
    except LlmError as exc:
        return ResearchPlan(), (f"检索词扩展失败，只用原始条件：{exc}",)

    try:
        plan = ResearchPlan.model_validate(
            {
                "keywords": raw.get("keywords") or [],
                "interests": raw.get("interests") or [],
                "reason": raw.get("reason") or "",
            }
        )
    except ValidationError:
        return ResearchPlan(), ("LLM 返回的检索词格式不对，已忽略",)

    keywords = [item.strip() for item in plan.keywords if item.strip()][:8]
    interests = [item for item in plan.interests if item in tags][:5]
    return (
        plan.model_copy(update={"keywords": keywords, "interests": interests}),
        (),
    )


def judge_candidates(
    question: str,
    candidates: Sequence[dict[str, object]],
    *,
    llm_config: ChatConfig | None,
    client=None,
) -> tuple[dict[str, Judgment], tuple[str, ...]]:
    """对一个批次候选逐条打分，返回 {event_id: Judgment}。

    id 对不上的、超出批次的、格式不合法的整条丢掉，保留其它有效结果。
    """
    if llm_config is None or not candidates:
        return {}, ()

    batch = list(candidates)[:MAX_JUDGE_CANDIDATES]
    allowed = {str(item.get("id")) for item in batch}

    try:
        raw = chat_json(
            llm_config, build_judge_messages(question, batch), client=client
        )
    except LlmError as exc:
        return {}, (f"候选评判失败，按原排序返回：{exc}",)

    try:
        parsed = JudgmentBatch.model_validate(
            {"judgments": raw.get("judgments") or []}
        )
    except ValidationError:
        return {}, ("LLM 返回的评判格式不对，已按原排序返回",)

    judgments: dict[str, Judgment] = {}
    for judgment in parsed.judgments:
        if judgment.id in allowed:
            judgments[judgment.id] = judgment

    warnings: tuple[str, ...] = ()
    if len(judgments) < len(batch):
        warnings = (
            f"有 {len(batch) - len(judgments)} 条候选没拿到评判，按原排序处理",
        )
    return judgments, warnings
