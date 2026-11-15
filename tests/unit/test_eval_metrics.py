from __future__ import annotations

import pytest

from eval.metrics import dedup_scores, f1_score, ndcg_at_k, precision_at_k


def test_precision_at_k() -> None:
    assert precision_at_k(["a", "b", "c"], {"a", "c"}, 2) == 0.5


def test_precision_at_k_returns_zero_for_empty_ranking() -> None:
    assert precision_at_k([], {"a"}, 3) == 0.0


def test_ndcg_is_one_for_perfect_order() -> None:
    grades = {"a": 2, "b": 1}
    assert ndcg_at_k(["a", "b"], grades, 10) == pytest.approx(1.0)


def test_ndcg_drops_when_order_is_reversed() -> None:
    grades = {"a": 2, "b": 1}
    assert ndcg_at_k(["b", "a"], grades, 10) < 1.0


def test_ndcg_ignores_unknown_ids() -> None:
    assert ndcg_at_k(["x"], {"a": 2}, 10) == 0.0


def test_ndcg_without_grades_returns_zero() -> None:
    assert ndcg_at_k(["a"], {}, 10) == 0.0


def test_dedup_scores() -> None:
    scores = dedup_scores(tp=8, fp=2, fn=2)

    assert scores["precision"] == pytest.approx(0.8)
    assert scores["recall"] == pytest.approx(0.8)
    assert scores["f1"] == pytest.approx(0.8)


def test_dedup_scores_without_cases() -> None:
    scores = dedup_scores(tp=0, fp=0, fn=0)

    assert scores["precision"] == 0.0
    assert scores["recall"] == 0.0
    assert scores["f1"] == 0.0


def test_f1_score() -> None:
    assert f1_score(1.0, 0.5) == pytest.approx(2 / 3)
