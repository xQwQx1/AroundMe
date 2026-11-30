"""Agent 评估指标：纯函数，方便单测。

和 `eval/metrics.py`（排序/去重）分开：
那边评“检索质量”，这边评“一轮任务有没有办成”——成功率、失败分类、成本、延迟。
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence


def percentile(values: Sequence[float], p: float) -> float:
    """线性插值分位数（p 用 0-100）。样本为空时返回 0。"""
    if not values:
        return 0.0
    ordered = sorted(float(value) for value in values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * (p / 100.0)
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    weight = position - low
    return ordered[low] * (1 - weight) + ordered[high] * weight


def item_count(result, data_kind: str) -> int:
    """按任务要求数“拿到了几条候选”。"""
    if data_kind == "events":
        return len(result.items)
    if data_kind == "places":
        return len(result.places)
    return len(result.items) + len(result.places)


def classify(result, expect: Mapping[str, object]) -> tuple[bool, str | None]:
    """判断一次运行算不算成功，失败的话给出类别。

    失败类别是给“改哪里”用的，不是给用户看的：
    no_tool / wrong_tools / tool_failed / empty_results / stopped / no_answer / slow。
    """
    kind = str(expect.get("kind") or "data")
    want = {str(item) for item in (expect.get("tools") or [])}
    min_items = int(expect.get("min_items") or 0)
    data_kind = str(expect.get("data_kind") or "any")

    if kind == "chat":
        if result.trace:
            return False, "used_tools"
        if not result.answer.strip():
            return False, "no_answer"
        return True, None

    if result.stopped_reason is not None:
        return False, "stopped"

    if result.mode == "fallback":
        # 没有 LLM 时评的是固定管道，只要求它给出候选，不要求工具。
        return (True, None) if item_count(result, data_kind) >= max(min_items, 1) else (
            False,
            "fallback_no_data",
        )

    calls = {entry.tool for entry in result.trace}
    ok_calls = {entry.tool for entry in result.trace if entry.status == "ok"}
    if want and not calls:
        return False, "no_tool"
    if want and not (want & calls):
        return False, "wrong_tools"
    if want and not (want & ok_calls):
        return False, "tool_failed"
    if min_items and item_count(result, data_kind) < min_items:
        return False, "empty_results"
    if not result.answer.strip():
        return False, "no_answer"
    return True, None


def summarize(outcomes: Sequence[Mapping[str, object]]) -> dict[str, object]:
    """汇总一组运行结果。所有比率都在 0-1 之间，延迟单位毫秒。"""
    total = len(outcomes)
    successes = [item for item in outcomes if item.get("success")]
    failures = Counter(
        str(item["failure"]) for item in outcomes if item.get("failure")
    )
    latencies = [float(item.get("latency_ms") or 0) for item in outcomes]

    def _mean(key: str) -> float:
        if not outcomes:
            return 0.0
        return sum(float(item.get(key) or 0) for item in outcomes) / len(outcomes)

    return {
        "tasks": total,
        "success": len(successes),
        "success_rate": (len(successes) / total) if total else 0.0,
        "failures": dict(failures),
        "avg_steps": _mean("steps"),
        "avg_tokens": _mean("tokens"),
        "avg_tool_calls": _mean("tool_calls"),
        "avg_replans": _mean("replans"),
        "p50_ms": percentile(latencies, 50),
        "p95_ms": percentile(latencies, 95),
        "total_tokens": int(sum(float(item.get("tokens") or 0) for item in outcomes)),
    }


def compare(before: Mapping[str, object], after: Mapping[str, object]) -> dict[str, float]:
    """对比两个变体（例如 critic 关闭 vs 打开），返回 after - before。"""
    return {
        "success_rate": float(after["success_rate"]) - float(before["success_rate"]),
        "avg_tokens": float(after["avg_tokens"]) - float(before["avg_tokens"]),
        "p95_ms": float(after["p95_ms"]) - float(before["p95_ms"]),
        "avg_steps": float(after["avg_steps"]) - float(before["avg_steps"]),
    }
