from __future__ import annotations

import pytest

from app.domain.errors import DomainValidationError
from app.domain.profile import apply_feedback, top_interests
from tests.factories import make_event, make_profile


def test_save_moves_weight_up_by_alpha() -> None:
    profile = make_profile(interests=(("爵士", 0.0),))
    event = make_event(tags=("爵士",))

    updated = apply_feedback(profile, event, "save")

    assert dict(updated.interests)["爵士"] == pytest.approx(0.2)


def test_click_moves_weight_less_than_save() -> None:
    profile = make_profile(interests=(("爵士", 0.0),))
    event = make_event(tags=("爵士",))

    saved = dict(apply_feedback(profile, event, "save").interests)["爵士"]
    clicked = dict(apply_feedback(profile, event, "click").interests)["爵士"]

    assert clicked < saved


def test_hide_pushes_weight_down() -> None:
    profile = make_profile(interests=(("爵士", 1.0),))
    event = make_event(tags=("爵士",))

    updated = apply_feedback(profile, event, "hide")

    assert dict(updated.interests)["爵士"] == pytest.approx(0.6)


def test_hide_does_not_create_new_interest() -> None:
    profile = make_profile(interests=())
    event = make_event(tags=("爵士",))

    updated = apply_feedback(profile, event, "hide")

    assert updated.interests == ()


def test_weight_is_clamped_to_one() -> None:
    profile = make_profile(interests=(("爵士", 1.0),))
    event = make_event(tags=("爵士",))

    updated = apply_feedback(profile, event, "save")

    assert dict(updated.interests)["爵士"] == 1.0


def test_unknown_action_is_rejected() -> None:
    with pytest.raises(DomainValidationError) as exc:
        apply_feedback(make_profile(), make_event(), "like")

    assert exc.value.field == "action"


def test_invalid_alpha_is_rejected() -> None:
    with pytest.raises(DomainValidationError):
        apply_feedback(make_profile(), make_event(), "save", alpha=0)


def test_top_interests_sorts_by_weight() -> None:
    profile = make_profile(interests=(("爵士", 0.2), ("展览", 0.9), ("咖啡", 0.5)))

    assert top_interests(profile, limit=2) == {"展览": 0.9, "咖啡": 0.5}
