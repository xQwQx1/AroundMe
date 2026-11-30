"""结果评审与重规划（critic / replan）。

一轮工具调用结束后，先做一次**确定性的**“证据够不够”检查（不花钱）：
搜索 0 条、查询工具全失败，这类事不需要模型判断。
确实不够时，再让模型写一份“下一轮怎么查”的修订意见，回到工具循环再试一次，
最多 `agent_max_replans` 次。

为什么两步：
- 确定性检查便宜、稳定、可测试，适合当“触发器”；
- 修订意见必须由模型写，否则就退化成写死的重试脚本（放大半径 → 再搜 → 再放大）。
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from app.llm.client import ChatConfig, chat_json

# 会返回“候选数据”的工具。数据库/路线类工具不计：它们不负责召回。
DATA_TOOLS = {
    "search_events": "活动",
    "find_venues": "去处",
    "web_search": "网页线索",
}


def detect_shortfalls(trace: Sequence[Any]) -> tuple[str, ...]:
    """从一轮工具轨迹里找出“证据不足”的确定性问题。"""
    data_calls = [entry for entry in trace if entry.tool in DATA_TOOLS]
    if not data_calls:
        return ()

    succeeded = [entry for entry in data_calls if entry.status == "ok"]
    if not succeeded:
        names = "、".join(dict.fromkeys(entry.tool for entry in data_calls))
        return (f"查询工具全部失败（{names}）",)

    problems: list[str] = []
    for entry in succeeded:
        count = entry.result.get("count")
        if count == 0:
            problems.append(f"{DATA_TOOLS[entry.tool]}搜索 0 条")
    return tuple(dict.fromkeys(problems))


REVISION_PROMPT = """你是 AroundMe 的结果评审。助手刚查了一轮数据，但结果可能不够。
请判断“换一种查法还有没有希望”，并给出下一轮的具体动作。

只输出一个 JSON 对象：
- retry：布尔。结果明显不够、换一种方式还能查到更好的，给 true；
  已经有足够数据、或者再查也没用（这个地方确实没有），给 false。
- hint：一句话说明下一轮要改什么（放大半径、换工具、换关键词、放宽预算……）。
- steps：字符串数组，1-3 条可执行的下一步（例如“用 radius_km=10 重搜演出”）。

规则：
1. 只在真有希望时 retry=true，不要为了凑数反复重试。
2. 不要编造活动，也不要建议抓取被禁止的站点。
3. 中文，简洁，不要解释这套 JSON 格式。
"""


class Revision(BaseModel):
    """模型给出的重规划意见。"""

    retry: bool = False
    hint: str = Field(default="", max_length=200)
    steps: list[str] = Field(default_factory=list, max_length=3)


def plan_revision(
    *,
    question: str,
    shortfalls: Sequence[str],
    trace: Sequence[Any],
    draft: str = "",
    previous_plan: Sequence[str] = (),
    llm_config: ChatConfig | None,
    client=None,
) -> Revision | None:
    """让模型读“问题 + 用过的工具 + 草稿”，写下一轮怎么查。

    任何失败（没配模型、限流、返回不是 JSON）都返回 None：
    评审是加分项，不能因为它出错就丢掉已经查到的结果。
    """
    if llm_config is None:
        return None

    tried = [
        {
            "tool": entry.tool,
            "status": entry.status,
            "count": entry.result.get("count"),
            "error": entry.result.get("error"),
        }
        for entry in trace
    ]
    payload = {
        "question": question,
        "problems": list(shortfalls),
        "previous_plan": list(previous_plan),
        "tried": tried,
        "draft_answer": (draft or "")[:300],
    }

    try:
        raw = chat_json(
            llm_config,
            [
                {"role": "system", "content": REVISION_PROMPT},
                {
                    "role": "user",
                    "content": _dump(payload),
                },
            ],
            client=client,
        )
    except Exception:  # noqa: BLE001 - 评审失败不该影响主流程
        return None

    try:
        return Revision.model_validate(
            {
                "retry": bool(raw.get("retry")),
                "hint": raw.get("hint") or "",
                "steps": [
                    item for item in (raw.get("steps") or []) if isinstance(item, str)
                ][:3],
            }
        )
    except ValidationError:
        return None


def _dump(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, default=str)
