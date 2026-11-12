from __future__ import annotations

from datetime import timedelta

import pytest

from app.domain.errors import DomainValidationError
from app.domain.ranking import RankingWeights, rank_scores, score_event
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
    # 没有兴趣时只剩距离和可信度：权重 0.3 和 0.2 重新归一化。
    score = _score(make_event(trust=None), distance_km=0.0, interests={})

    expected = (0.3 * 1.0 + 0.2 * 0.5) / 0.5
    assert score.total == pytest.approx(expected)
    assert score.interest_score == 0.0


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
        RankingWeights(interest=0.0, distance=0.0, trust=0.0)
    assert exc.value.field == "weights"


def test_zero_weight_components_still_need_something_to_score() -> None:
    # 兴趣权重给满，但用户没填兴趣；距离和可信度权重是 0，没有可算的分量。
    with pytest.raises(DomainValidationError) as exc:
        _score(
            make_event(),
            interests={},
            weights=RankingWeights(interest=1.0, distance=0.0, trust=0.0),
        )
    assert exc.value.field == "weights"
