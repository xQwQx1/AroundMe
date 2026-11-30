from __future__ import annotations

from datetime import timedelta

import pytest

from app.domain.errors import DomainValidationError
from app.domain.models import TimeWindow
from app.domain.ranking import (
    EventScore,
    RankingWeights,
    rank_scores,
    score_event,
    sort_by_distance,
)
from app.domain.trust import TrustAssessment
from tests.factories import make_event

START = make_event().start_at


def _score(
    event,
    *,
    distance_km: float = 1.0,
    interests: dict[str, float] | None = None,
    radius_km: float = 5.0,
    weights: RankingWeights | None = None,
):
    return score_event(
        event,
        distance_km=distance_km,
        radius_km=radius_km,
        interest_weights=interests or {},
        weights=weights,
    )


def test_matching_interest_ranks_higher() -> None:
    jazz = _score(make_event(id="jazz", tags=("爵士",)), interests={"爵士": 1.0})
    food = _score(make_event(id="food", tags=("美食",)), interests={"爵士": 1.0})

    assert jazz.total > food.total
    assert rank_scores([food, jazz])[0].event.id == "jazz"


def test_nearer_event_ranks_higher() -> None:
    near = _score(make_event(id="near"), distance_km=0.5)
    far = _score(make_event(id="far"), distance_km=4.5)

    assert rank_scores([far, near])[0].event.id == "near"


def test_higher_trust_ranks_higher() -> None:
    trusted = _score(make_event(id="trusted", trust=TrustAssessment(score=90)))
    doubtful = _score(make_event(id="doubtful", trust=TrustAssessment(score=10)))

    assert rank_scores([doubtful, trusted])[0].event.id == "trusted"


def test_missing_trust_gets_neutral_score() -> None:
    score = _score(make_event(trust=None))
    assert score.trust_score == 0.5


def test_no_interests_renormalizes_weights() -> None:
    # 没有兴趣时，兴趣分量退出，其余分量重新归一化。
    score = _score(make_event(trust=None), distance_km=0.0, interests={})

    weights = RankingWeights()
    active = {
        "distance": 1.0,
        "trust": 0.5,
        "freshness": 1.0,
        "novelty": 1.0,
        "popularity": 0.5,
    }
    expected = sum(getattr(weights, name) * value for name, value in active.items()) / sum(
        getattr(weights, name) for name in active
    )

    assert score.total == pytest.approx(expected)
    assert score.interest_score == 0.0
    assert "interest" not in score.components


def test_interest_score_is_capped_at_one() -> None:
    event = make_event(tags=("爵士", "演出"))
    score = _score(event, interests={"爵士": 0.8, "演出": 0.8})

    assert score.interest_score == 1.0
    assert score.matched_tags == tuple(sorted(("爵士", "演出")))


def test_matched_tags_are_sorted_and_partial() -> None:
    event = make_event(tags=("爵士", "演出", "咖啡"))
    score = _score(event, interests={"演出": 1.0, "爵士": 0.5})

    assert score.matched_tags == tuple(sorted(("演出", "爵士")))
    assert score.interest_score == pytest.approx(1.0)


def test_distance_score_is_zero_at_or_beyond_radius() -> None:
    at_edge = _score(make_event(), distance_km=5.0, radius_km=5.0)
    beyond = _score(make_event(), distance_km=9.0, radius_km=5.0)

    assert at_edge.distance_score == 0.0
    assert beyond.distance_score == 0.0
    assert beyond.distance_score >= 0.0


def test_rank_breaks_ties_by_start_time() -> None:
    early = _score(make_event(id="early", start_at=START))
    late = _score(make_event(id="late", start_at=START + timedelta(hours=1)))

    assert early.total == pytest.approx(late.total)
    assert rank_scores([late, early])[0].event.id == "early"


def test_rank_does_not_depend_on_input_order() -> None:
    first = _score(make_event(id="a"), distance_km=1.0)
    second = _score(make_event(id="b"), distance_km=2.0)

    assert rank_scores([second, first]) == rank_scores([first, second])


def test_negative_distance_is_rejected() -> None:
    with pytest.raises(DomainValidationError) as exc:
        _score(make_event(), distance_km=-1.0)
    assert exc.value.field == "distance_km"


def test_radius_must_be_positive() -> None:
    with pytest.raises(DomainValidationError) as exc:
        _score(make_event(), radius_km=0.0)
    assert exc.value.field == "radius_km"


@pytest.mark.parametrize("field", ["interest", "distance", "trust"])
def test_weights_must_be_between_zero_and_one(field: str) -> None:
    with pytest.raises(DomainValidationError) as exc:
        RankingWeights(**{field: 1.5})
    assert exc.value.field == field


def test_weights_cannot_all_be_zero() -> None:
    with pytest.raises(DomainValidationError) as exc:
        RankingWeights(
            interest=0.0,
            distance=0.0,
            time=0.0,
            budget=0.0,
            trust=0.0,
            freshness=0.0,
            novelty=0.0,
            popularity=0.0,
        )
    assert exc.value.field == "weights"


def test_zero_weight_components_still_need_something_to_score() -> None:
    # 只有兴趣有权重，但用户没填兴趣：没有任何可算的分量。
    with pytest.raises(DomainValidationError) as exc:
        _score(
            make_event(),
            interests={},
            weights=RankingWeights(
                interest=1.0,
                distance=0.0,
                time=0.0,
                budget=0.0,
                trust=0.0,
                freshness=0.0,
                novelty=0.0,
                popularity=0.0,
            ),
        )
    assert exc.value.field == "weights"


# ---------- P7 新分量 ----------


def test_time_window_scores_overlap_ratio() -> None:
    window = TimeWindow(start=START, end=START + timedelta(hours=2))
    event = make_event(
        start_at=START + timedelta(hours=1),
        end_at=START + timedelta(hours=3),
    )

    score = score_event(
        event,
        distance_km=0.0,
        radius_km=5.0,
        interest_weights={},
        time_window=window,
    )

    assert score.components["time"] == pytest.approx(0.5)


def test_budget_prefers_cheaper_option() -> None:
    cheap = make_event(is_free=False, price_min_cents=5000, price_max_cents=5000)
    pricey = make_event(is_free=False, price_min_cents=9000, price_max_cents=9000)

    cheap_score = score_event(
        cheap,
        distance_km=0.0,
        radius_km=5.0,
        interest_weights={},
        budget_max_cents=10000,
    )
    pricey_score = score_event(
        pricey,
        distance_km=0.0,
        radius_km=5.0,
        interest_weights={},
        budget_max_cents=10000,
    )

    assert cheap_score.components["budget"] > pricey_score.components["budget"]


def test_hidden_event_loses_novelty() -> None:
    fresh = score_event(make_event(), distance_km=1.0, radius_km=5.0, interest_weights={})
    hidden = score_event(
        make_event(),
        distance_km=1.0,
        radius_km=5.0,
        interest_weights={},
        seen_action="hide",
    )

    assert hidden.components["novelty"] == 0.0
    assert hidden.total < fresh.total


def test_popular_event_scores_higher() -> None:
    low = score_event(
        make_event(), distance_km=1.0, radius_km=5.0, interest_weights={}, popularity=0.1
    )
    high = score_event(
        make_event(), distance_km=1.0, radius_km=5.0, interest_weights={}, popularity=0.9
    )

    assert high.total > low.total


def test_reasons_mention_interest_and_distance() -> None:
    score = _score(
        make_event(tags=("爵士",)), distance_km=0.5, interests={"爵士": 1.0}
    )
    text = " ".join(score.reasons)

    assert "爵士" in text
    assert "步行" in text


def test_components_only_include_active_conditions() -> None:
    score = _score(make_event(), interests={})

    assert "interest" not in score.components
    assert "time" not in score.components
    assert "budget" not in score.components
    assert "distance" in score.components

def test_sort_by_distance_prefers_near_buckets_then_interest() -> None:
    from tests.factories import make_event

    def score(event_id: str, distance: float, matched: tuple[str, ...], total: float):
        return EventScore(
            event=make_event(id=event_id),
            distance_km=distance,
            matched_tags=matched,
            interest_score=1.0 if matched else 0.0,
            distance_score=0.5,
            trust_score=0.8,
            total=total,
            components={},
        )

    near = score("near", 0.4, (), 0.5)
    mid_match = score("mid-match", 0.7, ("爵士",), 0.6)
    mid_plain = score("mid-plain", 0.9, (), 0.9)
    far_match = score("far-match", 3.2, ("爵士",), 0.7)

    ordered = sort_by_distance([far_match, mid_plain, mid_match, near])

    assert [item.event.id for item in ordered] == [
        "near",
        "mid-match",
        "mid-plain",
        "far-match",
    ]
