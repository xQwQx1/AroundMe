"""Agent 循环：观察 → 决策 → 调工具 → 再观察。

三重预算，防止失控：
- 最多 6 步；
- 最多 20 秒；
- 最多 2 万 token。

任何一项超了都停下来，并把已经拿到的结果交给用户，而不是丢一个错误。
LLM 完全不可用时退回 P4 的规则解析 + 固定搜索管道。
"""

from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from app.agent.prompts import SYSTEM_PROMPT
from app.agent.tools import TOOL_SPECS, ToolContext, execute_tool
from app.application.catalog import list_tags
from app.application.search import SearchResult, search_events
from app.config import Settings
from app.domain.geo import GeoPoint
from app.domain.models import TimeWindow, UserQuery
from app.domain.ranking import EventScore
from app.infra.db.connection import connect
from app.infra.db.repositories.tool_call_repo import ToolCallRepository
from app.llm.client import ChatConfig, chat_completion
from app.llm.errors import LlmError
from app.llm.query import parse_query_text
from app.llm.schema import ParsedQuery
from app.llm.settings import chat_config_from_settings

MAX_STEPS = 6
MAX_SECONDS = 20.0
MAX_TOKENS = 20_000
FALLBACK_LIMIT = 5


@dataclass(frozen=True)
class ToolTrace:
    """一次工具调用的完整记录。result 用来回填给模型，summary 给人看。"""

    step: int
    tool: str
    arguments: dict[str, Any]
    status: str
    summary: str
    latency_ms: int
    call_id: str
    result: dict[str, Any]


@dataclass(frozen=True)
class AgentResult:
    mode: str  # "agent" | "fallback"
    answer: str
    items: tuple[EventScore, ...]
    shortlist: tuple[str, ...]
    trace: tuple[ToolTrace, ...]
    stopped_reason: str | None
    steps: int
    tokens: int


def run_agent(
    settings: Settings,
    question: str,
    *,
    client=None,
    now: datetime | None = None,
) -> AgentResult:
    moment = now or datetime.now(timezone.utc)
    config = chat_config_from_settings(settings)
    if config is None:
        return _fallback(settings, question, now=moment, reason="LLM 未启用")

    context = ToolContext(
        db_path=Path(settings.database_path),
        city=settings.city,
        now=moment,
    )
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": question},
    ]

    trace: list[ToolTrace] = []
    tokens = 0
    steps = 0
    stopped: str | None = None
    answer = ""
    started = time.monotonic()

    for step in range(1, MAX_STEPS + 1):
        steps = step

        if time.monotonic() - started > MAX_SECONDS:
            stopped = "timeout"
            break

        try:
            reply = chat_completion(
                config, messages, tools=TOOL_SPECS, client=client
            )
        except LlmError as exc:
            if context.last_results:
                answer = f"模型调用失败（{exc}），先给出已经找到的活动。"
                stopped = "llm_error"
                break
            return _fallback(settings, question, now=moment, reason=f"LLM 调用失败：{exc}")

        tokens += reply.total_tokens
        if tokens > MAX_TOKENS:
            stopped = "tokens"
            break

        messages.append(reply.message)
        tool_calls = reply.message.get("tool_calls") or []

        if not tool_calls:
            answer = str(reply.message.get("content") or "").strip()
            break

        for call in tool_calls:
            entry = _execute_call(step, call, context)
            trace.append(entry)
            _record_call(settings.database_path, entry)
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": entry.call_id,
                    "content": _dump(entry.result),
                }
            )
    else:
        stopped = "max_steps"

    if not answer:
        answer = _summarize(context.last_results, stopped)

    return AgentResult(
        mode="agent",
        answer=answer,
        items=tuple(context.last_results),
        shortlist=tuple(context.shortlist),
        trace=tuple(trace),
        stopped_reason=stopped,
        steps=steps,
        tokens=tokens,
    )


def _execute_call(step: int, call: dict[str, Any], context: ToolContext) -> ToolTrace:
    call_id = str(call.get("id") or f"call-{uuid4().hex[:8]}")
    function = call.get("function") or {}
    name = str(function.get("name") or "")
    raw_arguments = function.get("arguments")

    arguments: dict[str, Any] = {}
    error: str | None = None

    if isinstance(raw_arguments, dict):
        arguments = raw_arguments
    else:
        try:
            parsed = json.loads(raw_arguments or "{}") if raw_arguments else {}
        except json.JSONDecodeError:
            error = "工具参数不是合法 JSON"
            parsed = {}
        if not isinstance(parsed, dict):
            error = "工具参数必须是 JSON 对象"
            parsed = {}
        arguments = parsed

    started = time.perf_counter()
    if error is None:
        result = execute_tool(name, arguments, context)
    else:
        result = {"error": error}
    latency_ms = int((time.perf_counter() - started) * 1000)

    return ToolTrace(
        step=step,
        tool=name or "(未知工具)",
        arguments=arguments,
        status="error" if "error" in result else "ok",
        summary=_summary(result),
        latency_ms=latency_ms,
        call_id=call_id,
        result=result,
    )


def _record_call(db_path: Path, entry: ToolTrace) -> None:
    """写库失败不影响 Agent 继续跑：记录是附加价值，不是主流程。"""
    try:
        conn = connect(db_path)
    except sqlite3.Error:
        return

    try:
        with conn:
            ToolCallRepository(conn).record(
                step=entry.step,
                tool_name=entry.tool,
                arguments=entry.arguments,
                result_summary=entry.summary,
                latency_ms=entry.latency_ms,
                status=entry.status,
            )
    except sqlite3.Error:
        pass
    finally:
        conn.close()


def _fallback(
    settings: Settings, question: str, *, now: datetime, reason: str
) -> AgentResult:
    """固定管道：规则解析 → 搜索。保证没 LLM 时也有可用的答案。"""
    tags = [summary.tag for summary in list_tags(settings.database_path)]
    parsed = parse_query_text(question, tags=tags)
    query = _query_from_parsed(settings, parsed.query, now)
    result = search_events(settings.database_path, query)

    return AgentResult(
        mode="fallback",
        answer=_fallback_answer(parsed.query, result, reason),
        items=result.items,
        shortlist=(),
        trace=(),
        stopped_reason=reason,
        steps=0,
        tokens=0,
    )


def _query_from_parsed(
    settings: Settings, parsed: ParsedQuery, now: datetime
) -> UserQuery:
    city = settings.city
    if parsed.lat is not None and parsed.lng is not None:
        center = GeoPoint(parsed.lat, parsed.lng)
    else:
        center = GeoPoint(city.center_lat, city.center_lng)

    return UserQuery(
        center=center,
        city=city.name,
        radius_km=parsed.radius_km or city.default_radius_km,
        interests=tuple(parsed.interests),
        budget_max_cents=(
            None
            if parsed.budget_max_yuan is None
            else int(round(parsed.budget_max_yuan * 100))
        ),
        time_window=(
            TimeWindow(start=now, end=now + timedelta(days=parsed.days))
            if parsed.days is not None
            else None
        ),
        limit=FALLBACK_LIMIT,
    )


def _fallback_answer(
    parsed: ParsedQuery, result: SearchResult, reason: str
) -> str:
    parts: list[str] = []
    if parsed.interests:
        parts.append("兴趣 " + "、".join(parsed.interests))
    if parsed.budget_max_yuan is not None:
        parts.append(f"预算 ¥{parsed.budget_max_yuan:g}")
    if parsed.days is not None:
        parts.append(f"未来 {parsed.days} 天")
    condition = "、".join(parts) if parts else "默认条件"

    return (
        f"（{reason}）我按{condition}找到 {len(result.items)} 个活动，"
        "下面是排序结果。"
    )


def _summarize(results: list[EventScore], stopped: str | None) -> str:
    if not results:
        return "没有找到符合条件活动。可以放宽半径、预算或兴趣范围再试。"

    prefix = "达到停止条件，先给出目前找到的活动：" if stopped else "找到这些活动："
    lines = [prefix]
    for item in results[:5]:
        level = item.event.trust.level.value if item.event.trust else "未知"
        lines.append(
            f"- {item.event.title}（{item.distance_km:.1f} 公里，可信度 {level}）"
        )
    return "\n".join(lines)


def _dump(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, default=str)


def _summary(result: dict[str, Any]) -> str:
    text = _dump(result)
    return text if len(text) <= 300 else text[:300] + "…"
