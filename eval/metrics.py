"""评估指标：纯函数，方便单测。

nDCG 用的是 graded relevance：
- 2 = 非常相关（正是用户想要的）
- 1 = 有点相关
- 0 = 不相关

公式：DCG = Σ (2^rel - 1) / log2(rank + 1)，
再除以“理想排序”的 DCG 得到 0-1 的分数。
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence


def precision_at_k(
    ranked: Sequence[str], relevant: set[str], k: int
) -> float:
    """前 k 条里有多少是相关的。"""
    top = list(ranked)[:k]
    if not top:
        return 0.0
    return sum(1 for event_id in top if event_id in relevant) / len(top)


def ndcg_at_k(
    ranked: Sequence[str], grades: Mapping[str, float], k: int
) -> float:
    """按分级相关性算 nDCG@k，结果 0-1。"""

    def dcg(ids: Sequence[str]) -> float:
        total = 0.0
        for index, event_id in enumerate(ids[:k]):
            gain = 2 ** grades.get(event_id, 0) - 1
            if gain > 0:
                total += gain / math.log2(index + 2)
        return total

    actual = dcg(list(ranked))
    ideal_grades = sorted(grades.values(), reverse=True)[:k]
    ideal = sum(
        (2**grade - 1) / math.log2(index + 2)
        for index, grade in enumerate(ideal_grades)
        if grade > 0
    )
    return actual / ideal if ideal > 0 else 0.0


def f1_score(precision: float, recall: float) -> float:
    if precision + recall == 0:
        return 0.0
    return 2 * precision * recall / (precision + recall)


def dedup_scores(tp: int, fp: int, fn: int) -> dict[str, float | int]:
    """去重的 precision / recall / F1。"""
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    return {
        "precision": precision,
        "recall": recall,
        "f1": f1_score(precision, recall),
        "tp": tp,
        "fp": fp,
        "fn": fn,
    }
