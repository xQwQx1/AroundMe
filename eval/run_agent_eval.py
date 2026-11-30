"""Agent 任务评估：一组固定任务 → 成功率 / 失败分类 / 成本 / 延迟。

用法：
    python -m eval.run_agent_eval
    python -m eval.run_agent_eval --replans 0 --replans 1     # 对比 critic 开/关
    python -m app.cli eval-agent --limit 3

和 `eval/run_eval.py` 的分工：
- run_eval：检索质量（去重、nDCG、可信度），数据固定、不调 LLM；
- run_agent_eval：一轮对话能不能办成事，会调 LLM，因此结果是“通过率”而不是精确值。

任务集是 JSONL，一行一个任务。字段：
    id / question / lat / lng / label / max_seconds
    expect: {kind: data|chat, tools: [...], data_kind: events|places|any, min_items: n}
    requires: "map_key"   没配地图 key 时跳过（不计入成功率）
    optional: true        只报告，不计入成功率
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Callable, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.agent.runner import AgentResult, run_agent
from app.config import Settings, get_settings
from app.domain.geo import GeoPoint
from eval.agent_metrics import classify, compare, summarize

DEFAULT_TASKS = Path(__file__).with_name("agent_tasks.jsonl")
REPORT_DIR = Path(__file__).resolve().parent / "reports"


def load_tasks(path: Path | str = DEFAULT_TASKS) -> list[dict[str, Any]]:
    tasks: list[dict[str, Any]] = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        tasks.append(json.loads(line))
    return tasks


def run_task(
    settings: Settings,
    task: dict[str, Any],
    *,
    runner: Callable[..., AgentResult] | None = None,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """跑一个任务（repeat 次），返回每次的结果。"""
    runner = runner or run_agent
    moment = now or datetime.now(timezone.utc)
    expect = task.get("expect") or {}

    if task.get("requires") == "map_key" and settings.tencent_map_key is None:
        return [_skipped(task, "没有配置腾讯地图 key")]

    location = None
    if task.get("lat") is not None and task.get("lng") is not None:
        location = GeoPoint(float(task["lat"]), float(task["lng"]))

    outcomes: list[dict[str, Any]] = []
    for _ in range(int(task.get("repeat", 1))):
        started = time.perf_counter()
        error: str | None = None
        result: AgentResult | None = None
        try:
            result = runner(
                settings,
                str(task["question"]),
                current_location=location,
                location_label=task.get("label"),
                now=moment,
            )
        except Exception as exc:  # noqa: BLE001 - 评估要把崩溃也记成一次失败
            error = f"{type(exc).__name__}: {exc}"
        latency_ms = int((time.perf_counter() - started) * 1000)

        if result is None:
            outcomes.append(
                {
                    "id": task.get("id"),
                    "question": task.get("question"),
                    "success": False,
                    "failure": "error",
                    "error": error,
                    "latency_ms": latency_ms,
                    "steps": 0,
                    "tokens": 0,
                    "tool_calls": 0,
                    "replans": 0,
                    "items": 0,
                    "places": 0,
                    "tools": [],
                    "answer": "",
                }
            )
            continue

        success, failure = classify(result, expect)
        max_seconds = task.get("max_seconds")
        if success and max_seconds is not None and latency_ms > float(max_seconds) * 1000:
            success, failure = False, "slow"

        outcomes.append(
            {
                "id": task.get("id"),
                "question": task.get("question"),
                "success": success,
                "failure": failure,
                "error": None,
                "latency_ms": latency_ms,
                "steps": result.steps,
                "tokens": result.tokens,
                "tool_calls": len(result.trace),
                "replans": len(result.replans),
                "items": len(result.items),
                "places": len(result.places),
                "tools": [entry.tool for entry in result.trace],
                "mode": result.mode,
                "answer": result.answer[:200],
            }
        )
    return outcomes


def evaluate(
    settings: Settings,
    tasks: Sequence[dict[str, Any]],
    *,
    replans: int | None = None,
    runner: Callable[..., AgentResult] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """跑完整任务集，返回 {variant, outcomes, summary}。"""
    if replans is not None:
        settings = settings.model_copy(update={"agent_max_replans": int(replans)})

    outcomes: list[dict[str, Any]] = []
    for task in tasks:
        outcomes.extend(run_task(settings, task, runner=runner, now=now))

    scored = [
        item for item in outcomes
        if not item.get("skipped") and not item.get("optional")
    ]
    variant = (
        f"replans={settings.agent_max_replans}"
        if replans is not None
        else f"replans={settings.agent_max_replans}"
    )
    return {
        "variant": variant,
        "outcomes": outcomes,
        "summary": summarize(scored),
    }


def run_and_report(
    *,
    tasks_path: Path | str | None = None,
    db_path: Path | str | None = None,
    replans: Sequence[int] | None = None,
    repeat: int = 1,
    limit: int | None = None,
    no_llm: bool = False,
    json_path: Path | str | None = None,
    min_success: float = 0.0,
    runner: Callable[..., AgentResult] | None = None,
) -> int:
    tasks = load_tasks(tasks_path or DEFAULT_TASKS)
    if limit:
        tasks = tasks[: int(limit)]

    base = get_settings()
    updates: dict[str, Any] = {}
    if db_path:
        updates["database_path"] = Path(db_path)
    if no_llm:
        updates["enable_llm"] = False
    settings = base.model_copy(update=updates) if updates else base

    variants = list(replans) if replans else [None]
    reports = [
        evaluate(settings, tasks, replans=value, runner=runner)
        for value in variants
    ]

    for report in reports:
        _print_outcomes(report["outcomes"])
        _print_summary(report["variant"], report["summary"])

    if len(reports) == 2:
        _print_compare(reports[0]["summary"], reports[1]["summary"])

    payload = {
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "db": str(settings.database_path),
        "llm": bool(settings.enable_llm and settings.llm_api_key),
        "reports": reports,
    }
    path = Path(json_path) if json_path else _default_report_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n报告已写入：{path}")

    worst = min(float(report["summary"]["success_rate"]) for report in reports)
    if min_success and worst < float(min_success):
        print(f"低于门槛：成功率 {worst:.2%} < {float(min_success):.2%}")
        return 1
    return 0


def _skipped(task: dict[str, Any], reason: str) -> dict[str, Any]:
    return {
        "id": task.get("id"),
        "question": task.get("question"),
        "success": False,
        "failure": "skipped",
        "error": reason,
        "skipped": True,
        "optional": bool(task.get("optional")),
        "latency_ms": 0,
        "steps": 0,
        "tokens": 0,
        "tool_calls": 0,
        "replans": 0,
        "items": 0,
        "places": 0,
        "tools": [],
        "answer": "",
    }


def _default_report_path() -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return REPORT_DIR / f"agent-{stamp}.json"


def _print_outcomes(outcomes: Sequence[dict[str, Any]]) -> None:
    print("\n任务结果")
    print(f"{'id':<16}{'ok':<4}{'tools':<26}{'items':<7}{'steps':<7}{'repl':<6}{'ms':<8}failure")
    for item in outcomes:
        tools = ",".join(item.get("tools") or []) or "-"
        print(
            f"{str(item.get('id'))[:15]:<16}"
            f"{'✓' if item.get('success') else '✗':<4}"
            f"{tools[:25]:<26}"
            f"{item.get('items', 0):>2}/{item.get('places', 0):<4}"
            f"{item.get('steps', 0):<7}"
            f"{item.get('replans', 0):<6}"
            f"{item.get('latency_ms', 0):<8}"
            f"{item.get('failure') or ''}"
        )


def _print_summary(label: str, summary: dict[str, Any]) -> None:
    print(f"\n== {label} ==")
    print(
        f"成功率 {summary['success_rate']:.1%}（{summary['success']}/{summary['tasks']}）"
        f"  p50 {summary['p50_ms']:.0f}ms  p95 {summary['p95_ms']:.0f}ms"
    )
    print(
        f"平均步数 {summary['avg_steps']:.1f}  工具 {summary['avg_tool_calls']:.1f} 次"
        f"  重规划 {summary['avg_replans']:.1f} 次"
        f"  token {summary['avg_tokens']:.0f}/任务（共 {summary['total_tokens']}）"
    )
    failures = summary.get("failures") or {}
    if failures:
        detail = "、".join(f"{name} {count}" for name, count in sorted(failures.items()))
        print(f"失败分类：{detail}")


def _print_compare(before: dict[str, Any], after: dict[str, Any]) -> None:
    delta = compare(before, after)
    print("\n== 对比（后一个减前一个） ==")
    print(
        f"成功率 {delta['success_rate']:+.1%}"
        f"  平均步数 {delta['avg_steps']:+.1f}"
        f"  p95 {delta['p95_ms']:+.0f}ms"
        f"  token {delta['avg_tokens']:+.0f}/任务"
    )


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    parser = argparse.ArgumentParser(prog="eval-agent", description=__doc__)
    parser.add_argument("--tasks", default=None, help="任务集 JSONL 路径")
    parser.add_argument("--db", default=None, help="数据库路径（默认 data/aroundme.db）")
    parser.add_argument(
        "--replans",
        type=int,
        action="append",
        default=None,
        help="覆盖最大重规划次数；给两次（0 和 1）就能对比 critic 收益",
    )
    parser.add_argument("--repeat", type=int, default=1, help="每个任务重复几次")
    parser.add_argument("--limit", type=int, default=None, help="只跑前 N 个任务")
    parser.add_argument("--no-llm", action="store_true", help="关掉 LLM，评固定管道")
    parser.add_argument("--json", default=None, help="报告输出路径")
    parser.add_argument(
        "--min-success", type=float, default=0.0, help="成功率低于它时返回非 0（当门禁用）"
    )
    args = parser.parse_args(argv)

    return run_and_report(
        tasks_path=args.tasks,
        db_path=args.db,
        replans=args.replans,
        repeat=args.repeat,
        limit=args.limit,
        no_llm=args.no_llm,
        json_path=args.json,
        min_success=args.min_success,
    )


if __name__ == "__main__":
    raise SystemExit(main())
