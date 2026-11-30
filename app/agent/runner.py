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
import logging
import os
import re
import sqlite3
import time
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

from app.agent.critic import Revision, detect_shortfalls, plan_revision
from app.agent.prompts import SYSTEM_PROMPT
from app.agent.tools import TOOL_SPECS, ToolContext, execute_tool
from app.application.catalog import list_tags
from app.application.geocoding import geocode_text
from app.application.search import SearchResult, search_events
from app.config import Settings
from app.domain.geo import GeoPoint
from app.domain.models import TimeWindow, UserQuery
from app.domain.ranking import EventScore
from app.infra.db.connection import connect
from app.infra.db.repositories.tool_call_repo import ToolCallRepository
from app.infra.geocoding import geocoder_from_settings
from app.infra.places import place_client_from_settings
from app.infra.routing import route_client_from_settings
from app.infra.websearch import web_search_from_settings
from app.llm.client import ChatConfig, chat_completion, stream_completion
from app.llm.errors import LlmError
from app.llm.planner import make_plan, plan_lines
from app.llm.query import parse_query_text
from app.llm.schema import ParsedQuery
from app.llm.settings import chat_config_from_settings

# 默认预算；实际值从 Settings 读，本地小模型可以调大。
MAX_STEPS = 6
MAX_SECONDS = 20.0
MAX_TOKENS = 20_000
FALLBACK_LIMIT = 5

logger = logging.getLogger(__name__)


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
class ReplanRecord:
    """一次“结果不够 → 重规划”的记录，给界面解释为什么又查了一遍。"""

    round: int
    problems: tuple[str, ...]
    hint: str
    steps: tuple[str, ...]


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
    plan: tuple[str, ...] = ()
    places: tuple = ()
    replans: tuple[ReplanRecord, ...] = ()


def run_agent(
    settings: Settings,
    question: str,
    *,
    client=None,
    now: datetime | None = None,
    history: Sequence[dict[str, str]] | None = None,
    allow_web: bool = False,
    plan_first: bool = False,
    temperature: float | None = None,
    current_location: GeoPoint | None = None,
    location_label: str | None = None,
    location_text: str | None = None,
    memory: Sequence[str] = (),
    conversation_summary: str | None = None,
    on_event: Callable[[dict[str, Any]], None] | None = None,
    stream: bool = False,
) -> AgentResult:
    """跑一轮 Agent。

    current_location 是界面上已经确定的位置（浏览器定位/选区域/粘贴坐标）。
    给了它就直接当圆心，并写进系统提示：模型不用猜，也不会从城市中心开始找。

    memory / conversation_summary 是长期偏好和旧对话摘要，都会进系统提示。
    on_event 用来做流式：计划、工具调用、重规划、回答增量都会回调出去；
    stream=True 时模型调用走 SSE（不然只回调事件，不产生 token 级增量）。
    """
    emit = on_event or (lambda _event: None)
    moment = now or datetime.now(timezone.utc)
    config = chat_config_from_settings(settings)
    if config is not None and temperature is not None:
        config = replace(config, temperature=temperature)
    if config is None:
        return _fallback(settings, question, now=moment, reason="LLM 未启用")

    max_steps = settings.agent_max_steps
    max_seconds = settings.agent_max_seconds
    max_tokens = settings.agent_max_tokens

    context = ToolContext(
        db_path=Path(settings.database_path),
        city=settings.city,
        now=moment,
        geocoder=geocoder_from_settings(settings),
        route_client=route_client_from_settings(settings),
        place_client=place_client_from_settings(settings),
        web_searcher=web_search_from_settings(settings),
        allow_web=allow_web,
        location=current_location,
    )
    # 圆心优先级：界面定位 > 侧边栏手填地点 > 句子里提到的地点。
    # 都在模型调用之前先定下来：模型经常忘了调 resolve_location，
    # 于是“番禺广场附近”变成从城市中心（越秀）找，位置就错了。
    _seed_location(context, moment, location_text)
    _seed_location(context, moment, _guess_location(question))

    system_prompt = SYSTEM_PROMPT
    if current_location is not None:
        label = (location_label or "当前定位").strip()
        system_prompt += _location_note(label, current_location)
    if location_text:
        place = location_text.strip()
        system_prompt += (
            f"\n用户还在侧边栏填了出发地点：{place}（手填，未必精确）。"
            "这一轮的圆心已经按它定好了，不要再为它调 resolve_location。"
            f"用户问“我在哪/现在定位是哪里”时，回答“你现在在{place}附近（手填地点）”，"
            "不要说“还没定位”——你已经知道他的出发地点了。"
        )
    if context.location is None:
        # 不知道用户在哪儿时，距离只能相对城市中心说，不能写“距离您”。
        system_prompt += (
            "\n本轮没有用户定位：搜索圆心是城市中心（越秀/天河一带）。"
            "回答里的距离要写成“距市中心”，不要写“距离您”。"
        )
    if allow_web:
        system_prompt += (
            "\n本次已开启联网搜索工具 web_search：本地库不够时可以调用它，"
            "但搜索结果只是外部摘要，必须判断可信度，并在回答里给出来源链接。"
        )
    # 上下文工程：旧对话摘要 + 长期偏好。
    # 摘要负责“接得上”，偏好负责“记得住”，两者都不该在回答里被原样复述。
    if conversation_summary:
        system_prompt += (
            "\n之前对话的摘要（更早的内容已经压缩，需要时参考）：\n"
            + conversation_summary
        )
    if memory:
        system_prompt += (
            "\n用户长期偏好（来自之前的对话和收藏/隐藏，可参考，不要生硬复述）：\n"
            + "\n".join(f"- {line}" for line in memory)
            + "\n用户没说具体兴趣时，可以从中挑相关标签传给 search_events。"
        )
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system_prompt}
    ]
    # 多轮对话：只回放最近几条文本消息，工具调用细节不重放，避免上下文爆炸。
    if history:
        messages.extend(
            {"role": item["role"], "content": item["content"]}
            for item in history[-8:]
            if item.get("role") in {"user", "assistant"} and item.get("content")
        )
    messages.append({"role": "user", "content": question})

    # 先写计划：让用户看到“它打算怎么查”，模型后面可以调整。
    # 闲聊不写计划：给“你好”生成一份查询计划既没意义，也会让回答变得很机械。
    plan: tuple[str, ...] = ()
    if config is not None and plan_first and _needs_tools(question):
        planned, _ = make_plan(question, llm_config=config, client=client)
        plan = plan_lines(planned)
        if plan:
            messages.insert(
                1,
                {
                    "role": "system",
                    "content": "执行计划：\n"
                    + "\n".join(plan)
                    + "\n按计划执行；发现不对可以调整。",
                },
            )
            emit({"event": "plan", "plan": list(plan)})

    trace: list[ToolTrace] = []
    replans: list[ReplanRecord] = []
    tokens = 0
    steps = 0
    stopped: str | None = None
    answer = ""
    started = time.monotonic()
    max_replans = settings.agent_max_replans
    attempt = 0

    while True:
        attempt += 1
        attempt_result = _loop_once(
            config=config,
            messages=messages,
            context=context,
            client=client,
            question=question,
            remaining_steps=max_steps - steps,
            started=started,
            max_seconds=max_seconds,
            tokens_before=tokens,
            max_tokens=max_tokens,
            record=lambda entry: _record_call(settings.database_path, entry),
            emit=on_event,
            on_delta=(
                (lambda text: emit({"event": "delta", "text": text}))
                if stream
                else None
            ),
        )
        trace.extend(attempt_result.trace)
        steps += attempt_result.steps
        tokens += attempt_result.tokens
        answer = attempt_result.answer
        stopped = attempt_result.stopped

        if attempt_result.fallback_reason:
            return _fallback(
                settings, question, now=moment, reason=attempt_result.fallback_reason
            )

        # 达预算、超时、模型报错就停：这些情况下重查大概率重复同样的失败。
        if stopped is not None:
            break
        # 闲聊不需要证据，也不用重规划。
        if not _needs_tools(question):
            break

        shortfalls = detect_shortfalls(attempt_result.trace)
        if not shortfalls:
            break
        if attempt > max_replans:
            break

        revision = plan_revision(
            question=question,
            shortfalls=shortfalls,
            trace=attempt_result.trace,
            draft=answer,
            previous_plan=plan,
            llm_config=config,
            client=client,
        )
        # 评审没给出意见（限流/返回不合格式）就不再重试：
        # 模型这会儿多半也不健康，再跑一轮只会多烧一次请求。
        if revision is None or not revision.retry:
            break

        replans.append(
            ReplanRecord(
                round=attempt,
                problems=shortfalls,
                hint=revision.hint,
                steps=tuple(revision.steps),
            )
        )
        logger.warning(
            "replan round=%d problems=%s hint=%s",
            attempt,
            "；".join(shortfalls),
            revision.hint or "-",
        )
        emit(
            {
                "event": "replan",
                "round": attempt,
                "problems": list(shortfalls),
                "hint": revision.hint,
                "plan": list(revision.steps),
            }
        )
        messages.append(
            {
                "role": "system",
                "content": _replan_note(shortfalls, revision),
            }
        )
        answer = ""

    if not answer:
        answer = _summarize(context.last_results, stopped)

    # 整轮一次工具都没调：如果这是个需要事实的问题，回答可能全是编的，
    # 退回本地搜索管道；纯闲聊则允许直接回答。
    if not trace and stopped is None and _needs_tools(question):
        logger.warning("agent produced no tools for a data question; falling back")
        fallback = _fallback(
            settings, question, now=moment, reason="模型没有调用工具"
        )
        return replace(
            fallback,
            answer="（这次没有查到实时数据，先用本地库的结果）\n"
            + fallback.answer,
        )

    logger.debug(
        "agent finished mode=agent steps=%d tokens=%d tools=%d replans=%d stopped=%s",
        steps,
        tokens,
        len(trace),
        len(replans),
        stopped or "-",
    )
    return AgentResult(
        mode="agent",
        answer=answer,
        items=tuple(context.last_results),
        shortlist=tuple(context.shortlist),
        trace=tuple(trace),
        stopped_reason=stopped,
        steps=steps,
        tokens=tokens,
        plan=plan,
        places=tuple(context.last_venues),
        replans=tuple(replans),
    )


@dataclass(frozen=True)
class _Attempt:
    """一次工具循环的结果。重规划时会把多次 attempt 累加成最终结果。"""

    answer: str
    stopped: str | None
    trace: tuple[ToolTrace, ...]
    steps: int
    tokens: int
    fallback_reason: str | None = None


def _loop_once(
    *,
    config: ChatConfig,
    messages: list[dict[str, Any]],
    context: ToolContext,
    client,
    question: str,
    remaining_steps: int,
    started: float,
    max_seconds: float,
    tokens_before: int,
    max_tokens: int,
    record,
    emit: Callable[[dict[str, Any]], None] | None = None,
    on_delta: Callable[[str], None] | None = None,
) -> _Attempt:
    """从“观察 → 决策 → 调工具”跑到模型给出回答（或预算用尽）。

    单独抽出来是为了让重规划能“再跑一轮”：预算（步数/秒数/token）跨轮共享，
    不会因为重试而翻倍。

    on_delta 不为空时，模型调用走 SSE，回答的增量会边生成边回调出去。
    """
    trace: list[ToolTrace] = []
    tokens = 0
    steps = 0
    answer = ""
    stopped: str | None = None
    needs_tools = _needs_tools(question)
    nudged = False

    for step in range(1, remaining_steps + 1):
        steps = step

        if time.monotonic() - started > max_seconds:
            stopped = "timeout"
            break

        try:
            if on_delta is None:
                reply = chat_completion(
                    config, messages, tools=TOOL_SPECS, client=client
                )
            else:
                reply = stream_completion(
                    config,
                    messages,
                    tools=TOOL_SPECS,
                    on_delta=on_delta,
                    client=client,
                )
        except LlmError as exc:
            logger.warning("llm call failed: %s", exc)
            if context.last_results:
                return _Attempt(
                    answer=f"模型调用失败（{exc}），先给出已经找到的活动。",
                    stopped="llm_error",
                    trace=tuple(trace),
                    steps=steps,
                    tokens=tokens,
                )
            return _Attempt(
                answer="",
                stopped=None,
                trace=tuple(trace),
                steps=steps,
                tokens=tokens,
                fallback_reason=f"LLM 调用失败：{exc}",
            )

        tokens += reply.total_tokens
        if tokens_before + tokens > max_tokens:
            stopped = "tokens"
            break

        messages.append(reply.message)
        tool_calls = reply.message.get("tool_calls") or []

        if not tool_calls:
            # 第一次就“直接回答”通常是在编：没有工具结果却给出距离/地点。
            # 先提醒一次，仍不调用工具就走本地兜底，绝不把臆造内容当结果。
            if not trace and not nudged and needs_tools and steps == 1:
                nudged = True
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            "请先调用工具查询真实数据（search_events / find_venues / "
                            "plan_route），再基于结果回答。不要凭记忆给出地名、距离、"
                            "时间或票价。"
                        ),
                    }
                )
                continue

            answer = str(reply.message.get("content") or "").strip()
            break

        for call in tool_calls:
            entry = _execute_call(step, call, context)
            trace.append(entry)
            record(entry)
            logger.info(
                "tool %s status=%s %dms count=%s",
                entry.tool,
                entry.status,
                entry.latency_ms,
                entry.result.get("count", "-"),
            )
            if emit is not None:
                emit(
                    {
                        "event": "tool",
                        "tool": entry.tool,
                        "status": entry.status,
                        "summary": entry.summary,
                        "latency_ms": entry.latency_ms,
                    }
                )
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": entry.call_id,
                    "content": _dump(entry.result),
                }
            )
    else:
        stopped = "max_steps"

    return _Attempt(
        answer=answer,
        stopped=stopped,
        trace=tuple(trace),
        steps=steps,
        tokens=tokens,
    )


def _replan_note(shortfalls: Sequence[str], revision: Revision) -> str:
    """把评审意见写回对话，让模型带着“上一轮为什么不够”再查一次。"""
    lines = [
        "上一轮结果不足：" + "；".join(shortfalls) + "。",
        f"评审建议：{revision.hint or '换一种查法'}",
    ]
    if revision.steps:
        lines.append("下一步：\n" + "\n".join(f"- {step}" for step in revision.steps))
    lines.append(
        "请按建议重新查询，然后基于新结果回答；不要重复完全相同的工具参数。"
    )
    return "\n".join(lines)


def _debug_location() -> bool:
    return os.environ.get("AROUNDME_DEBUG_LOCATION") == "1"


def _seed_location(context: ToolContext, moment: datetime, text: str | None) -> None:
    """把一个地点文本解析成圆心；失败就算了，别影响主流程。"""
    if context.location is not None or not text:
        return
    try:
        located = geocode_text(
            context.db_path,
            context.city,
            text.strip(),
            geocoder=context.geocoder,
            now=moment,
        )
    except Exception as exc:  # noqa: BLE001 - 解析不出地点不该中断一轮对话
        if _debug_location():
            print(f"[location] {text!r} failed: {exc!r}")
        return

    context.location = located.point
    if _debug_location():
        print(f"[location] {text!r} -> {located.point}")


# 问句里出现这些词，说明需要真实数据；纯闲聊不需要工具。
# 注意别放“哪里”“怎么”“今天”“明天”这类词：它们会出现在
# “你知道现在定位是哪里嘛”“你是谁”这种纯对话里，一放就把闲聊逼成搜索。
_TOOL_HINTS = (
    "推荐",
    "附近",
    "周边",
    "哪家",
    "路线",
    "多远",
    "多久",
    "怎么走",
    "怎么去",
    "活动",
    "演出",
    "展览",
    "好吃",
    "美食",
    "散步",
    "骑行",
    "去哪",
)


def _needs_tools(question: str) -> bool:
    return any(hint in question for hint in _TOOL_HINTS)


def _location_note(label: str, point: GeoPoint) -> str:
    """把界面上的定位写进系统提示。

    有了这条，模型问“我在哪”时能直接回答，也不会把“附近”当成城市中心。
    """
    return (
        f"\n用户当前定位（应用里已经确定，直接采信）：{label}，"
        f"坐标 {point.lat:.4f}, {point.lng:.4f}。\n"
        "用户问“我在哪 / 现在定位是哪里 / 你知道我在哪吗”时，"
        "直接用这条信息回答，不要调工具、不要编别的地址。\n"
        "用户说“附近/周边”时，这个坐标就是圆心，直接用，不必再 resolve_location。"
    )



def _guess_location(question: str) -> str | None:
    """从“我在番禺广场附近”“我住在番禺”这类句子里抓一个地点名。"""
    patterns = (
        r"我在([\u4e00-\u9fa5A-Za-z0-9]{2,12}?)(?:附近|周边|这边|这附近)",
        r"在([\u4e00-\u9fa5A-Za-z0-9]{2,12}?)(?:附近|周边)",
        r"^([\u4e00-\u9fa5A-Za-z0-9]{2,12}?)(?:附近|周边)",
        r"从([\u4e00-\u9fa5A-Za-z0-9]{2,12}?)(?:出发|骑车|步行|开车|坐车)",
        # “我住在番禺/我家在天河”：用户主动说了住哪，没理由还从城市中心搜。
        r"我(?:住在|住|家在|家住在)([\u4e00-\u9fa5A-Za-z0-9]{2,12})",
    )
    for pattern in patterns:
        match = re.search(pattern, question)
        if match:
            return match.group(1)
    return None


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
