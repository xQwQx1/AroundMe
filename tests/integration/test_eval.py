from __future__ import annotations

from pathlib import Path

from eval.run_eval import _ensure_db, check_thresholds, evaluate


def test_eval_meets_thresholds(tmp_path: Path) -> None:
    db_path = tmp_path / "eval.db"
    _ensure_db(db_path)

    report = evaluate(db_path)

    assert check_thresholds(report) == []
    assert report["dedup"]["f1"] >= 0.8
    assert report["ranking"]["ndcg_at_10"] > 0
    assert report["trust"]["a_count"] > 0
    assert report["latency"]["runs"] == 30


def test_thresholds_detect_regressions() -> None:
    report = {
        "dedup": {"f1": 0.1},
        "ranking": {"ndcg_at_10": 0.1, "precision_at_3": 0.1},
        "trust": {"a_precision": 0.1},
        "latency": {"p95_ms": 999.0},
    }

    failures = check_thresholds(report)

    assert len(failures) == 5
