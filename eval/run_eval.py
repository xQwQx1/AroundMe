"""离线评估入口。

用法：
    python -m eval.run_eval
    python -m eval.run_eval --db data/eval.db

做的事：
1. 去重：25 对人工标注样本，算 precision / recall / F1；
2. 排序：5 个查询的分级相关性，算 nDCG@10 / P@3；
3. 可信度：A 级活动的 precision；
4. 延迟：同一查询跑 30 次，看 p50 / p95。

任何一项低于阈值，命令返回非 0，可以当回归门禁用。
"""

from __future__ import annotations

import argparse
import json
import statistics
import tempfile
import time
from collections.abc import Iterator
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.application.curation import refresh_trust
from app.application.multi_ingest import ingest_all
from app.application.search import search_events
from app.config import Settings
from app.domain.dedup import DUPLICATE_THRESHOLD, compare_events
from app.domain.geo import GeoPoint
from app.domain.models import Event, EventSource, UserQuery
from app.infra.db.connection import connect
from app.infra.db.migrate import migrate
from app.infra.db.repositories.event_repo import EventRepository
from eval.metrics import dedup_scores, ndcg_at_k, precision_at_k

FIXED_NOW = datetime(2026, 11, 12, 6, 0, tzinfo=timezone.utc)
DATASET_DIR = Path(__file__).resolve().parent / "datasets"

THRESHOLDS: dict[str, float] = {
    "dedup_f1": 0.80,
    "ndcg_at_10": 0.65,
    "precision_at_3": 0.55,
    "a_precision": 0.90,
    "p95_ms": 100.0,
}


def _ensure_db(db_path: Path) -> Settings:
    """建库并导入所有来源；时间固定，保证结果可复现。

    评估是回归基线：只用本地数据源，不访问外网，
    免得某天站点改版或断网导致指标飘。
    """
    migrate(db_path)
    settings = Settings(
        _env_file=None,
        database_path=db_path,
        enable_live_sources=False,
        # 评估集是围绕合成种子数据构造的，必须导入；否则跑出来全是 0。
        enable_demo_sources=True,
    )
    ingest_all(settings, now=FIXED_NOW)
    refresh_trust(db_path, now=FIXED_NOW, city_bbox=settings.city.bbox)
    return settings


def evaluate(db_path: Path | str) -> dict[str, Any]:
    path = Path(db_path)
    settings = Settings(
        _env_file=None,
        database_path=path,
        enable_live_sources=False,
        enable_demo_sources=True,
    )
    return {
        "dedup": evaluate_dedup(),
        "ranking": evaluate_ranking(settings),
        "trust": evaluate_trust(path),
        "latency": evaluate_latency(settings),
    }


def evaluate_dedup() -> dict[str, float | int]:
    tp = fp = fn = 0

    for pair in _read_jsonl("dedup_pairs.jsonl"):
        left = _event_from_dict(pair["a"])
        right = _event_from_dict(pair["b"])
        result = compare_events(left, right)
        predicted = result is not None and result.score >= DUPLICATE_THRESHOLD

        if pair["label"]:
            tp += int(predicted)
            fn += int(not predicted)
        else:
            fp += int(predicted)

    return dedup_scores(tp, fp, fn)


def evaluate_ranking(settings: Settings) -> dict[str, float | int]:
    ndcgs: list[float] = []
    precisions: list[float] = []

    for item in _read_jsonl("relevance.jsonl"):
        query = UserQuery(
            center=GeoPoint(
                settings.city.center_lat, settings.city.center_lng
            ),
            city=settings.city.name,
            radius_km=item.get("radius_km", 30),
            interests=tuple(item.get("interests", ())),
            budget_max_cents=_cents(item.get("budget_max_yuan")),
            limit=10,
        )
        result = search_events(settings.database_path, query, now=FIXED_NOW)
        ranked = [score.event.id or "" for score in result.items]

        grades = item["grades"]
        ndcgs.append(ndcg_at_k(ranked, grades, 10))
        relevant = {key for key, grade in grades.items() if grade >= 1}
        precisions.append(precision_at_k(ranked, relevant, 3))

    return {
        "ndcg_at_10": _mean(ndcgs),
        "precision_at_3": _mean(precisions),
        "queries": len(ndcgs),
    }


def evaluate_trust(db_path: Path) -> dict[str, Any]:
    labels = {
        item["event_id"]: item["label"]
        for item in _read_jsonl("trust_labels.jsonl")
    }

    with closing(connect(db_path)) as conn:
        events = EventRepository(conn).list_all_events()

    distribution = {"A": 0, "B": 0, "C": 0, "D": 0}
    a_total = a_supported = 0

    for event in events:
        if event.trust is None:
            continue
        level = event.trust.level.value
        distribution[level] += 1
        if level == "A":
            a_total += 1
            if labels.get(event.id or "", "thin") == "supported":
                a_supported += 1

    return {
        "a_precision": a_supported / a_total if a_total else 0.0,
        "a_count": a_total,
        "distribution": distribution,
    }


def evaluate_latency(settings: Settings, runs: int = 30) -> dict[str, float | int]:
    query = UserQuery(
        center=GeoPoint(settings.city.center_lat, settings.city.center_lng),
        city=settings.city.name,
        radius_km=30,
        interests=("音乐",),
        limit=10,
    )

    samples: list[float] = []
    for _ in range(runs):
        started = time.perf_counter()
        search_events(settings.database_path, query, now=FIXED_NOW)
        samples.append((time.perf_counter() - started) * 1000)

    samples.sort()
    p95_index = min(len(samples) - 1, max(0, int(round(0.95 * len(samples))) - 1))
    return {
        "p50_ms": statistics.median(samples),
        "p95_ms": samples[p95_index],
        "runs": runs,
    }


def check_thresholds(report: dict[str, Any]) -> list[str]:
    failures: list[str] = []

    def check(name: str, value: float) -> None:
        limit = THRESHOLDS[name]
        if value < limit:
            failures.append(f"{name}={value:.3f} < {limit:.2f}")

    check("dedup_f1", report["dedup"]["f1"])
    check("ndcg_at_10", report["ranking"]["ndcg_at_10"])
    check("precision_at_3", report["ranking"]["precision_at_3"])
    check("a_precision", report["trust"]["a_precision"])

    if report["latency"]["p95_ms"] > THRESHOLDS["p95_ms"]:
        failures.append(
            f"p95_ms={report['latency']['p95_ms']:.1f} > {THRESHOLDS['p95_ms']:.0f}"
        )

    return failures


def print_report(report: dict[str, Any]) -> None:
    dedup = report["dedup"]
    ranking = report["ranking"]
    trust = report["trust"]
    latency = report["latency"]

    print("== 去重 ==")
    print(
        f"  P={dedup['precision']:.3f}  R={dedup['recall']:.3f}  "
        f"F1={dedup['f1']:.3f}  (tp={dedup['tp']} fp={dedup['fp']} fn={dedup['fn']})"
    )

    print("== 排序 ==")
    print(
        f"  nDCG@10={ranking['ndcg_at_10']:.3f}  "
        f"P@3={ranking['precision_at_3']:.3f}  "
        f"({ranking['queries']} 个查询)"
    )

    print("== 可信度 ==")
    dist = trust["distribution"]
    print(
        f"  A 级 {trust['a_count']} 条，precision={trust['a_precision']:.3f}  "
        f"分布 A{dist['A']} B{dist['B']} C{dist['C']} D{dist['D']}"
    )

    print("== 延迟 ==")
    print(
        f"  p50={latency['p50_ms']:.1f}ms  p95={latency['p95_ms']:.1f}ms  "
        f"({latency['runs']} 次)"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="eval")
    parser.add_argument("--db", type=Path, default=None, help="复用一个数据库文件")
    args = parser.parse_args(argv)

    if args.db is not None:
        settings = _ensure_db(args.db)
        del settings
        report = evaluate(args.db)
    else:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "eval.db"
            _ensure_db(db_path)
            report = evaluate(db_path)

    print_report(report)

    failures = check_thresholds(report)
    if failures:
        print("\n未通过阈值：")
        for failure in failures:
            print(f"  - {failure}")
        return 1

    print("\n全部指标达标。")
    return 0


def _read_jsonl(name: str) -> Iterator[dict[str, Any]]:
    path = DATASET_DIR / name
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                yield json.loads(line)


def _event_from_dict(data: dict[str, Any]) -> Event:
    start_at = datetime.fromisoformat(
        data.get("start_at", "2026-11-15T20:00:00+08:00")
    )
    geo = GeoPoint(*data["geo"]) if data.get("geo") else None

    return Event(
        id=data.get("id", "eval"),
        title=data["title"],
        start_at=start_at,
        city=data.get("city", "广州"),
        venue_name=data.get("venue_name"),
        geo=geo,
        tags=tuple(data.get("tags", ())),
        sources=(
            EventSource(
                source_id="eval",
                external_id="eval",
                match_confidence=1.0,
            ),
        ),
    )


def _cents(value: float | None) -> int | None:
    return None if value is None else int(round(value * 100))


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


if __name__ == "__main__":
    raise SystemExit(main())
