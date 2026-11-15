"""Agent 接口的编排：运行循环，再把结果翻译成响应模型。"""

from __future__ import annotations

from fastapi import HTTPException

from app.agent.runner import run_agent
from app.api.schemas import AgentRequest, AgentResponse, AgentTraceOut
from app.api.search import to_search_item
from app.config import Settings


def run_agent_request(settings: Settings, request: AgentRequest) -> AgentResponse:
    # 功能开关：Agent 是可选模式，默认关闭，固定管道永远可用。
    if not settings.enable_agent:
        raise HTTPException(
            status_code=503,
            detail="Agent 未启用：请设置 AROUNDME_ENABLE_AGENT=true",
        )

    result = run_agent(settings, request.question)

    return AgentResponse(
        mode=result.mode,
        answer=result.answer,
        items=[to_search_item(score) for score in result.items],
        shortlist=list(result.shortlist),
        trace=[
            AgentTraceOut(
                step=entry.step,
                tool=entry.tool,
                arguments=entry.arguments,
                status=entry.status,
                summary=entry.summary,
                latency_ms=entry.latency_ms,
            )
            for entry in result.trace
        ],
        stopped_reason=result.stopped_reason,
        steps=result.steps,
        tokens=result.tokens,
    )
