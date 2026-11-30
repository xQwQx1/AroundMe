"""Agent 评估的判定与汇总：纯函数，不用跑模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from types import SimpleNamespace

from eval.agent_metrics import classify, compare, percentile, summarize


@dataclass
class FakeTrace:
    tool: str
    status: str = "ok"
    result: dict = field(default_factory=dict)


def _result(
    *,
    mode: str = "agent",
    items: int = 0,
    places: int = 0,
    trace: list[FakeTrace] | None = None,
    stopped: str | None = None,
    answer: str = "好的",
):
    return SimpleNamespace(
        mode=mode,
        answer=answer,
        items=[object()] * items,
        places=[object()] * places,
        trace=trace or [],
        stopped_reason=stopped,
    )


def test_classify_data_task_success() -> None:
    result = _result(
        places=2, trace=[FakeTrace("find_venues", result={"count": 2})]
    )
    expect = {"kind": "data", "tools": ["find_venues"], "data_kind": "places", "min_items": 1}
    assert classify(result, expect) == (True, None)


def test_classify_wrong_tool() -> None:
    result = _result(trace=[FakeTrace("search_events")])
    expect = {"kind": "data", "tools": ["find_venues"], "data_kind": "places", "min_items": 1}
    assert classify(result, expect) == (False, "wrong_tools")


def test_classify_tool_failed() -> None:
    result = _result(trace=[FakeTrace("find_venues", status="error")])
    expect = {"kind": "data", "tools": ["find_venues"], "data_kind": "places", "min_items": 1}
    assert classify(result, expect) == (False, "tool_failed")


def test_classify_no_tools_at_all() -> None:
    result = _result()
    expect = {"kind": "data", "tools": ["search_events"], "data_kind": "events", "min_items": 1}
    assert classify(result, expect) == (False, "no_tool")


def test_classify_empty_results() -> None:
    result = _result(trace=[FakeTrace("search_events", result={"count": 0})])
    expect = {"kind": "data", "tools": ["search_events"], "data_kind": "events", "min_items": 1}
    assert classify(result, expect) == (False, "empty_results")


def test_classify_chat_should_not_use_tools() -> None:
    result = _result(trace=[FakeTrace("search_events")])
    assert classify(result, {"kind": "chat"}) == (False, "used_tools")


def test_classify_chat_success() -> None:
    assert classify(_result(), {"kind": "chat"}) == (True, None)


def test_classify_stopped() -> None:
    result = _result(stopped="max_steps", trace=[FakeTrace("search_events")])
    assert classify(result, {"kind": "data"}) == (False, "stopped")


def test_classify_fallback_with_results_is_ok() -> None:
    result = _result(mode="fallback", items=3)
    assert classify(result, {"kind": "data", "data_kind": "events", "min_items": 1}) == (
        True,
        None,
    )


def test_classify_fallback_without_results() -> None:
    result = _result(mode="fallback", items=0)
    assert classify(result, {"kind": "data", "data_kind": "events", "min_items": 1}) == (
        False,
        "fallback_no_data",
    )


def test_percentile_interpolates() -> None:
    assert percentile([], 95) == 0.0
    assert percentile([10], 95) == 10.0
    assert percentile([10, 20], 50) == 15.0
    assert percentile([1, 2, 3, 4, 5], 95) == 4.8


def test_summarize_counts_failures_and_cost() -> None:
    summary = summarize(
        [
            {"success": True, "failure": None, "latency_ms": 100, "steps": 2, "tokens": 10, "tool_calls": 1, "replans": 0},
            {"success": False, "failure": "empty_results", "latency_ms": 300, "steps": 4, "tokens": 30, "tool_calls": 2, "replans": 1},
        ]
    )
    assert summary["tasks"] == 2
    assert summary["success_rate"] == 0.5
    assert summary["failures"] == {"empty_results": 1}
    assert summary["avg_steps"] == 3.0
    assert summary["total_tokens"] == 40
    assert summary["p50_ms"] == 200


def test_compare_returns_delta() -> None:
    before = {"success_rate": 0.5, "avg_tokens": 100.0, "p95_ms": 200.0, "avg_steps": 4.0}
    after = {"success_rate": 0.75, "avg_tokens": 160.0, "p95_ms": 260.0, "avg_steps": 5.0}
    delta = compare(before, after)
    assert delta["success_rate"] == 0.25
    assert delta["avg_tokens"] == 60.0
