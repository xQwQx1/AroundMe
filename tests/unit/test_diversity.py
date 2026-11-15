from __future__ import annotations

from app.domain.diversity import diversify
from app.domain.ranking import EventScore
from tests.factories import make_event


def _score(event, total: float = 1.0) -> EventScore:
    return EventScore(
        event=event,
        distance_km=0.0,
        matched_tags=(),
        interest_score=0.0,
        distance_score=1.0,
        trust_score=0.5,
        total=total,
        components={},
    )


def test_caps_same_category() -> None:
    scores = [
        _score(make_event(id=f"e{i}", category="市集", venue_name=f"场馆{i}"))
        for i in range(4)
    ]

    kept = diversify(scores, limit=10)

    assert len(kept) == 2


def test_caps_same_venue() -> None:
    scores = [
        _score(make_event(id=f"e{i}", category=f"类型{i}", venue_name="广州大剧院"))
        for i in range(3)
    ]

    kept = diversify(scores, limit=10)

    assert len(kept) == 1


def test_respects_limit() -> None:
    scores = [
        _score(make_event(id=f"e{i}", category=f"类型{i}", venue_name=f"场馆{i}"))
        for i in range(5)
    ]

    assert len(diversify(scores, limit=3)) == 3


def test_missing_category_and_venue_are_not_capped() -> None:
    scores = [
        _score(make_event(id=f"e{i}", category=None, venue_name=None)) for i in range(3)
    ]

    assert len(diversify(scores, limit=3)) == 3


def test_keeps_highest_scored_first() -> None:
    high = _score(make_event(id="high", category="A", venue_name="v1"), total=0.9)
    low = _score(make_event(id="low", category="B", venue_name="v2"), total=0.1)

    kept = diversify([high, low], limit=2)

    assert [item.event.id for item in kept] == ["high", "low"]
