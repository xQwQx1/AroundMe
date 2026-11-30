"""把一段较早的对话压成摘要。

历史只回放最近 8 条，更早的内容靠摘要承接：
“用户想找周末爵士，预算 150，已经推荐过 3 个 livehouse，嫌太远”。
"""

from __future__ import annotations

from app.llm.client import ChatConfig, chat_json
from app.llm.errors import LlmError

SUMMARY_PROMPT = """你是 AroundMe 的对话摘要助手。把给定的旧对话压成 3-5 行中文摘要。
只输出一个 JSON 对象：{"summary": "..."}

保留这些信息（有就写，没有就跳过）：
- 用户想做什么、去过/问过哪些地方
- 用户明确说过的偏好：兴趣、预算、区域、同行的人
- 已经推荐过什么、用户态度（接受/嫌远/嫌贵/没找到）
- 还没解决的问题

不要写客套话，不要重复原文，不要编造。每行不超过 40 字。
"""


def summarize_conversation(
    messages: list[dict],
    *,
    previous: str | None,
    llm_config: ChatConfig | None,
    client=None,
) -> str | None:
    """返回新摘要；失败时返回 None（调用方保留旧摘要继续用）。"""
    if llm_config is None or not messages:
        return None

    transcript = "\n".join(
        f"{item.get('role')}: {item.get('content')}" for item in messages
    )[:4000]
    prompt = transcript
    if previous:
        prompt = f"已有摘要：\n{previous}\n\n需要并入的新对话：\n{transcript}"

    try:
        raw = chat_json(
            llm_config,
            [
                {"role": "system", "content": SUMMARY_PROMPT},
                {"role": "user", "content": prompt},
            ],
            client=client,
        )
    except LlmError:
        return None

    summary = str(raw.get("summary") or "").strip()
    return summary or None
