"""对话接口：把历史、摘要、长期记忆带进 Agent，形成多轮对话。

历史只存 user/assistant 文本，下一轮回放最近 8 条；
更早的内容压成 chat_summary 里的几行摘要，和长期偏好一起进系统提示。
工具调用仍然每轮重新决策，不依赖上一轮的工具结果。

两个入口共用一个 `_prepare` + `_after_turn`：
- POST /chat        普通 JSON（测试和脚本用）
- POST /chat/stream SSE 流式（页面用，边跑边显示）
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Iterator
from dataclasses import dataclass
from uuid import uuid4

from app.agent.runner import AgentResult, run_agent
from app.agent.stream import run_agent_stream
from app.api.schemas import (
    AgentTraceOut,
    ChatHistoryResponse,
    ChatMessageOut,
    ChatPlaceOut,
    ChatRequest,
    ChatResponse,
    ReplanOut,
)
from app.api.search import to_search_item
from app.api.venues import _map_url
from app.application.memory import (
    conversation_summary,
    memory_brief,
    refresh_summary,
    remember_message,
)
from app.config import Settings
from app.domain.geo import GeoPoint
from app.infra.db.connection import connect
from app.infra.db.repositories.agent_run_repo import AgentRunRepository
from app.infra.db.repositories.chat_repo import ChatRepository
from app.llm.settings import chat_config_from_settings

DEFAULT_PROFILE = "demo-user"
HISTORY_LIMIT = 8

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _TurnContext:
    session_id: str
    profile_id: str
    history: list[dict[str, str]]
    memory: tuple[str, ...]
    summary: str | None
    location: GeoPoint | None


def run_chat(settings: Settings, request: ChatRequest) -> ChatResponse:
    ctx = _prepare(settings, request)
    started = time.monotonic()

    result = _run(settings, request, ctx)
    latency_ms = int((time.monotonic() - started) * 1000)
    _after_turn(settings, request, ctx, result, latency_ms)

    return _response(ctx.session_id, result)


def run_chat_stream(settings: Settings, request: ChatRequest) -> Iterator[str]:
    """SSE：start →（plan/tool/replan/delta）* → done / error。"""
    ctx = _prepare(settings, request)
    started = time.monotonic()

    yield _sse(
        "start",
        {
            "session_id": ctx.session_id,
            "history_count": len(ctx.history),
            "summary": bool(ctx.summary),
            "memory": list(ctx.memory),
        },
    )

    result: AgentResult | None = None
    try:
        for event in run_agent_stream(
            settings,
            request.message,
            history=ctx.history,
            allow_web=request.allow_web,
            plan_first=True,
            temperature=0.4,
            current_location=ctx.location,
            location_label=request.location_label,
            location_text=request.location_text,
            memory=ctx.memory,
            conversation_summary=ctx.summary,
        ):
            if event.get("event") == "done":
                result = event["result"]
                continue
            payload = {key: value for key, value in event.items() if key != "event"}
            yield _sse(str(event.get("event")), payload)
    except Exception as exc:  # noqa: BLE001 - 流里的异常要变成一条事件，而不是断连
        yield _sse("error", {"message": str(exc)})
        return

    if result is None:
        yield _sse("error", {"message": "Agent 没有返回结果"})
        return

    latency_ms = int((time.monotonic() - started) * 1000)
    _after_turn(settings, request, ctx, result, latency_ms)
    payload = _response(ctx.session_id, result).model_dump(mode="json")
    yield _sse("done", payload)


def _prepare(settings: Settings, request: ChatRequest) -> _TurnContext:
    session_id = request.session_id or uuid4().hex[:16]
    profile_id = request.profile_id or DEFAULT_PROFILE

    conn = connect(settings.database_path)
    try:
        history = ChatRepository(conn).recent(session_id, limit=HISTORY_LIMIT)
    finally:
        conn.close()

    location = (
        GeoPoint(request.lat, request.lng)
        if request.lat is not None and request.lng is not None
        else None
    )

    return _TurnContext(
        session_id=session_id,
        profile_id=profile_id,
        history=history,
        memory=_safe(lambda: memory_brief(settings.database_path, profile_id), ()) or (),
        summary=_safe(lambda: conversation_summary(settings.database_path, session_id)),
        location=location,
    )


def _run(
    settings: Settings, request: ChatRequest, ctx: _TurnContext
) -> AgentResult:
    return run_agent(
        settings,
        request.message,
        history=ctx.history,
        allow_web=request.allow_web,
        plan_first=True,
        current_location=ctx.location,
        location_label=request.location_label,
        location_text=request.location_text,
        memory=ctx.memory,
        conversation_summary=ctx.summary,
        # 对话需要一点“人味”，全 0 温度会让回答很生硬；
        # 工具参数仍靠 Pydantic 兜底，不会因为温度高就乱填。
        temperature=0.4,
    )


def _after_turn(
    settings: Settings,
    request: ChatRequest,
    ctx: _TurnContext,
    result: AgentResult,
    latency_ms: int,
) -> None:
    """落库 + 记忆 + 摘要。后两步失败不影响已经给出的回答。"""
    conn = connect(settings.database_path)
    try:
        with conn:
            repo = ChatRepository(conn)
            repo.append(ctx.session_id, "user", request.message)
            repo.append(ctx.session_id, "assistant", result.answer)
    finally:
        conn.close()

    # 轨迹表是“可验证性”的地基，但表不存在（没跑迁移）也不该让对话失败。
    _safe(lambda: _record_run(settings, ctx, request, result, latency_ms))

    logger.info(
        "chat turn session=%s mode=%s steps=%d tools=%d replans=%d tokens=%d "
        "latency=%dms stopped=%s",
        ctx.session_id,
        result.mode,
        result.steps,
        len(result.trace),
        len(result.replans),
        result.tokens,
        latency_ms,
        result.stopped_reason or "-",
    )

    config = chat_config_from_settings(settings)
    if config is None:
        return

    facts = _safe(
        lambda: remember_message(
            settings.database_path,
            ctx.profile_id,
            request.message,
            llm_config=config,
        )
    )
    if facts:
        logger.info(
            "memory updated profile=%s facts=%s",
            ctx.profile_id,
            ",".join(fact.value for fact in facts),
        )

    summary = _safe(
        lambda: refresh_summary(
            settings.database_path,
            ctx.session_id,
            llm_config=config,
        )
    )
    if summary:
        logger.info("summary refreshed session=%s chars=%d", ctx.session_id, len(summary))


def _record_run(
    settings: Settings,
    ctx: _TurnContext,
    request: ChatRequest,
    result: AgentResult,
    latency_ms: int,
) -> None:
    conn = connect(settings.database_path)
    try:
        with conn:
            AgentRunRepository(conn).record(
                session_id=ctx.session_id,
                question=request.message,
                answer=result.answer,
                mode=result.mode,
                steps=result.steps,
                tokens=result.tokens,
                tool_calls=len(result.trace),
                replans=len(result.replans),
                stopped_reason=result.stopped_reason,
                latency_ms=latency_ms,
            )
    finally:
        conn.close()


def _response(session_id: str, result: AgentResult) -> ChatResponse:
    return ChatResponse(
        session_id=session_id,
        answer=result.answer,
        mode=result.mode,
        items=[to_search_item(item) for item in result.items],
        places=[
            ChatPlaceOut(
                name=hit.venue.name,
                category=hit.venue.category,
                distance_km=round(hit.distance_km, 3),
                address=hit.venue.address,
                district=hit.venue.district,
                tel=hit.venue.tel,
                lat=hit.venue.geo.lat,
                lng=hit.venue.geo.lng,
                map_url=_map_url(hit.venue.name, hit.venue.geo),
            )
            for hit in result.places
        ],
        plan=list(result.plan),
        replans=[
            ReplanOut(
                round=item.round,
                problems=list(item.problems),
                hint=item.hint,
                plan=list(item.steps),
            )
            for item in result.replans
        ],
        trace=[
            AgentTraceOut(
                step=entry.step,
                tool=entry.tool,
                arguments=dict(entry.arguments or {}),
                status=entry.status,
                summary=entry.summary,
                latency_ms=entry.latency_ms,
            )
            for entry in result.trace
        ],
        steps=result.steps,
        tokens=result.tokens,
    )


def load_chat_history(settings: Settings, session_id: str) -> ChatHistoryResponse:
    """取回一个会话的文本历史。

    只恢复文本：活动卡片/计划不入库，刷新后以文本为准，想再看卡片就追问一次。
    """
    conn = connect(settings.database_path)
    try:
        rows = ChatRepository(conn).history(session_id, limit=40)
    finally:
        conn.close()

    return ChatHistoryResponse(
        session_id=session_id,
        messages=[
            ChatMessageOut(role=row["role"], content=row["content"])
            for row in rows
            if row.get("content")
        ],
    )


def _sse(event: str, payload: dict) -> str:
    return (
        f"event: {event}\n"
        f"data: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n"
    )


def _safe(func, default=None):
    """记忆/摘要失败（库没建、字段异常）不该让用户拿不到回答。"""
    try:
        return func()
    except Exception:  # noqa: BLE001
        return default
