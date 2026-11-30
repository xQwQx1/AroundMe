"""Agent 评估跑批：任务判定、异常、跳过、报告落盘。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.agent.runner import AgentResult, ToolTrace
from app.config import Settings
from eval.run_agent_eval import evaluate, main, run_task


def _trace(tool: str = "find_venues", status: str = "ok") -> ToolTrace:
    return ToolTrace(
        step=1,
        tool=tool,
        arguments={},
        status=status,
        summary="",
        latency_ms=5,
        call_id="c1",
        result={"count": 2},
    )


def _result(**kwargs) -> AgentResult:
    defaults = {
        "mode": "agent",
        "answer": "给这几个。",
        "items": (),
        "shortlist": (),
        "trace": (_trace(),),
        "stopped_reason": None,
        "steps": 2,
        "tokens": 12,
    }
    defaults.update(kwargs)
    return AgentResult(**defaults)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(_env_file=None, database_path=tmp_path / "eval.db")


def test_run_task_success(settings: Settings) -> None:
    task = {
        "id": "t1",
        "question": "番禺附近有什么好吃的",
        "expect": {"kind": "data", "tools": ["find_venues"], "data_kind": "places", "min_items": 1},
    }

    outcomes = run_task(settings, task, runner=lambda *a, **k: _result(places=(object(),)))

    assert len(outcomes) == 1
    assert outcomes[0]["success"] is True
    assert outcomes[0]["tools"] == ["find_venues"]


def test_run_task_records_exception(settings: Settings) -> None:
    def boom(*args, **kwargs):
        raise RuntimeError("模型挂了")

    outcomes = run_task(settings, {"id": "t2", "question": "q"}, runner=boom)

    assert outcomes[0]["success"] is False
    assert outcomes[0]["failure"] == "error"
    assert "模型挂了" in outcomes[0]["error"]


def test_run_task_skips_when_map_key_missing(settings: Settings) -> None:
    task = {
        "id": "route",
        "question": "怎么走",
        "requires": "map_key",
        "expect": {"kind": "data", "tools": ["plan_route"]},
    }

    outcomes = run_task(settings, task, runner=lambda *a, **k: _result())

    assert outcomes[0]["skipped"] is True
    assert outcomes[0]["failure"] == "skipped"


def test_run_task_marks_slow(settings: Settings, monkeypatch) -> None:
    ticks = iter([0.0, 2.0])
    monkeypatch.setattr("eval.run_agent_eval.time.perf_counter", lambda: next(ticks))
    task = {
        "id": "slow",
        "question": "q",
        "max_seconds": 1,
        "expect": {"kind": "data", "tools": ["find_venues"], "data_kind": "places", "min_items": 1},
    }

    outcomes = run_task(
        settings, task, runner=lambda *a, **k: _result(places=(object(),))
    )

    assert outcomes[0]["failure"] == "slow"
    assert outcomes[0]["success"] is False


def test_evaluate_summarizes_and_ignores_skipped(settings: Settings) -> None:
    tasks = [
        {
            "id": "ok",
            "question": "q1",
            "expect": {"kind": "data", "tools": ["find_venues"], "data_kind": "places", "min_items": 1},
        },
        {
            "id": "bad",
            "question": "q2",
            "expect": {"kind": "data", "tools": ["search_events"], "data_kind": "events", "min_items": 1},
        },
        {
            "id": "route",
            "question": "q3",
            "requires": "map_key",
            "expect": {"kind": "data", "tools": ["plan_route"]},
        },
    ]

    def runner(settings, question, **kwargs):
        if question == "q1":
            return _result(places=(object(),))
        return _result(trace=(_trace("search_events", status="ok"),))

    report = evaluate(settings, tasks, runner=runner)

    assert report["summary"]["tasks"] == 2  # 跳过的不算
    assert report["summary"]["success_rate"] == 0.5
    assert report["summary"]["failures"] == {"empty_results": 1}


def test_main_writes_report(settings: Settings, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        "eval.run_agent_eval.run_agent",
        lambda *args, **kwargs: _result(places=(object(),)),
    )
    out = tmp_path / "report.json"

    code = main(["--limit", "1", "--json", str(out), "--no-llm"])

    assert code == 0
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["reports"]
    assert payload["reports"][0]["summary"]["tasks"] == 1


def test_main_fails_below_threshold(settings: Settings, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        "eval.run_agent_eval.run_agent",
        lambda *args, **kwargs: _result(places=(object(),)),
    )

    code = main(
        ["--limit", "1", "--json", str(tmp_path / "r.json"), "--no-llm", "--min-success", "1.5"]
    )

    assert code == 1
