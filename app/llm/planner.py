"""执行计划：先让模型说清“准备怎么查”，再进入工具循环。

这一步是“工作流可见”的关键：
- 计划只有 2-4 步，每步说明查什么、用哪个工具；
- 计划会作为系统提示注入后面的工具循环，模型可以按计划执行、也可以临场调整；
- 计划失败（模型不返回 JSON）不影响主流程，直接跳过。
"""

from __future__ import annotations

from pydantic import BaseModel, Field, ValidationError

from app.llm.client import ChatConfig, chat_json
from app.llm.errors import LlmError

PLAN_PROMPT = """你是 AroundMe 的行程规划助手。根据用户这句话，先写一个 2-4 步的查询计划，只输出一个 JSON 对象。

字段：
- goal：一句话说明要帮用户达成什么
- steps：数组，每项包含
  - title：这一步做什么（不超过 20 字）
  - tool：要用的工具名（search_events / find_venues / plan_route / web_search / resolve_location，可为 null）
  - reason：为什么需要这一步

规则：
1. 计划要围绕“查真实数据”，不要编造活动或地点。
2. 用户只是闲聊或问你能做什么时，steps 返回空数组。
3. 简洁，最多 4 步。
4. 只输出一个 JSON 对象。
"""


class PlanStep(BaseModel):
    title: str = Field(min_length=1, max_length=40)
    tool: str | None = Field(default=None, max_length=40)
    reason: str = Field(default="", max_length=120)


class Plan(BaseModel):
    goal: str = Field(default="", max_length=120)
    steps: list[PlanStep] = Field(default_factory=list, max_length=4)


def make_plan(
    question: str,
    *,
    llm_config: ChatConfig | None,
    client=None,
) -> tuple[Plan, tuple[str, ...]]:
    if llm_config is None:
        return Plan(), ()

    try:
        raw = chat_json(
            llm_config,
            [
                {"role": "system", "content": PLAN_PROMPT},
                {"role": "user", "content": question},
            ],
            client=client,
        )
    except LlmError:
        return Plan(), ()

    try:
        plan = Plan.model_validate(
            {"goal": raw.get("goal") or "", "steps": raw.get("steps") or []}
        )
    except ValidationError:
        return Plan(), ()

    return plan, ()


def plan_lines(plan: Plan) -> tuple[str, ...]:
    return tuple(
        f"{index}. {step.title}"
        + (f"（{step.tool}）" if step.tool else "")
        for index, step in enumerate(plan.steps, start=1)
    )
