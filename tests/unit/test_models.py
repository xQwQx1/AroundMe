from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.domain.enums import EventStatus, TrustLevel
from app.domain.errors import DomainValidationError
from app.domain.models import TimeWindow, compute_content_hash
from app.domain.trust import TrustAssessment, trust_level_from_score
from tests.factories import (
    make_event,
    make_profile,
    make_query,
    make_raw_record,
    make_source,
)

START = datetime(2026, 11, 15, 20, 0, tzinfo=timezone.utc)


# ---------- Event ----------


def test_event_accepts_valid_data() -> None:
    event = make_event()
    assert event.title == "广州爵士夜"
    assert event.city == "广州"
    assert event.tags == ("爵士", "演出")
    assert event.status is EventStatus.ACTIVE


@pytest.mark.parametrize("title", ["", "   ", " 爵士"])
def test_event_rejects_invalid_title(title: str) -> None:
    with pytest.raises(DomainValidationError) as exc:
        make_event(title=title)
    assert exc.value.field == "title"


def test_event_rejects_naive_start() -> None:
    with pytest.raises(DomainValidationError) as exc:
        make_event(start_at=datetime(2026, 11, 15, 20, 0))
    assert exc.value.field == "start_at"


def test_event_rejects_naive_end() -> None:
    with pytest.raises(DomainValidationError) as exc:
        make_event(end_at=datetime(2026, 11, 15, 22, 0))
    assert exc.value.field == "end_at"


def test_event_rejects_end_before_start() -> None:
    with pytest.raises(DomainValidationError) as exc:
        make_event(end_at=START - timedelta(hours=1))
    assert exc.value.field == "end_at"


def test_event_allows_same_start_and_end() -> None:
    event = make_event(end_at=START)
    assert event.end_at == START


def test_event_rejects_negative_price() -> None:
    with pytest.raises(DomainValidationError) as exc:
        make_event(is_free=False, price_min_cents=-1)
    assert exc.value.field == "price_min_cents"


def test_event_rejects_price_max_below_min() -> None:
    with pytest.raises(DomainValidationError) as exc:
        make_event(is_free=False, price_min_cents=1000, price_max_cents=500)
    assert exc.value.field == "price_max_cents"


def test_free_event_rejects_nonzero_price() -> None:
    # 先把价格区间设成合法的 100-100，专门验证“免费活动价格必须为 0”这条规则。
    with pytest.raises(DomainValidationError) as exc:
        make_event(is_free=True, price_min_cents=100, price_max_cents=100)
    assert exc.value.field == "is_free"


def test_event_requires_at_least_one_source() -> None:
    with pytest.raises(DomainValidationError) as exc:
        make_event(sources=())
    assert exc.value.field == "sources"


def test_event_rejects_non_http_booking_url() -> None:
    with pytest.raises(DomainValidationError) as exc:
        make_event(booking_url="ftp://example.com/1")
    assert exc.value.field == "booking_url"


def test_event_rejects_duplicate_tags() -> None:
    with pytest.raises(DomainValidationError) as exc:
        make_event(tags=("爵士", "爵士"))
    assert exc.value.field == "tags"


def test_event_rejects_blank_tag() -> None:
    with pytest.raises(DomainValidationError) as exc:
        make_event(tags=("爵士", " "))
    assert exc.value.field == "tags"


def test_event_allows_missing_geo() -> None:
    event = make_event(geo=None)
    assert event.geo is None


def test_event_is_active_at() -> None:
    event = make_event()
    assert not event.is_active_at(START - timedelta(minutes=1))
    assert event.is_active_at(START)
    assert event.is_active_at(START + timedelta(hours=1))
    assert event.is_active_at(START + timedelta(hours=2))
    assert not event.is_active_at(START + timedelta(hours=2, minutes=1))


def test_cancelled_event_is_never_active() -> None:
    event = make_event(status=EventStatus.CANCELLED)
    assert not event.is_active_at(START)


def test_event_overlaps_matching_window() -> None:
    event = make_event()  # 20:00 - 22:00

    assert event.overlaps(
        TimeWindow(start=START - timedelta(hours=1), end=START + timedelta(hours=1))
    )
    assert not event.overlaps(
        TimeWindow(start=START + timedelta(hours=3), end=START + timedelta(hours=4))
    )


def test_instant_event_overlaps_only_inside_window() -> None:
    event = make_event(end_at=START)

    assert event.overlaps(
        TimeWindow(start=START - timedelta(hours=1), end=START + timedelta(hours=1))
    )
    assert not event.overlaps(
        TimeWindow(start=START + timedelta(minutes=1), end=START + timedelta(hours=1))
    )


def test_event_overlaps_rejects_non_window() -> None:
    with pytest.raises(DomainValidationError) as exc:
        make_event().overlaps("2026-11-15")
    assert exc.value.field == "window"


# ---------- TimeWindow ----------


def test_time_window_accepts_valid_range() -> None:
    window = TimeWindow(start=START, end=START + timedelta(hours=2))
    assert window.contains(START)
    assert not window.contains(window.end)
    assert window.overlaps(START + timedelta(hours=1), START + timedelta(hours=3))
    assert not window.overlaps(window.end, START + timedelta(hours=3))


def test_time_window_rejects_empty_or_reversed_range() -> None:
    with pytest.raises(DomainValidationError) as exc:
        TimeWindow(start=START, end=START)
    assert exc.value.field == "end"


def test_time_window_rejects_naive_datetime() -> None:
    with pytest.raises(DomainValidationError):
        TimeWindow(start=START, end=datetime(2026, 11, 15, 22, 0))


# ---------- UserQuery ----------


def test_user_query_accepts_valid_data() -> None:
    query = make_query()
    assert query.city == "广州"
    assert query.radius_km == 5.0
    assert query.interests == ("爵士", "展览")


@pytest.mark.parametrize("radius", [0, 0.4, 50.1, 100])
def test_user_query_rejects_invalid_radius(radius: float) -> None:
    with pytest.raises(DomainValidationError) as exc:
        make_query(radius_km=radius)
    assert exc.value.field == "radius_km"


def test_user_query_rejects_negative_budget() -> None:
    with pytest.raises(DomainValidationError) as exc:
        make_query(budget_max_cents=-1)
    assert exc.value.field == "budget_max_cents"


def test_user_query_rejects_duplicate_interests() -> None:
    with pytest.raises(DomainValidationError) as exc:
        make_query(interests=("爵士", "爵士"))
    assert exc.value.field == "interests"


@pytest.mark.parametrize("limit", [0, 101])
def test_user_query_rejects_invalid_limit(limit: int) -> None:
    with pytest.raises(DomainValidationError) as exc:
        make_query(limit=limit)
    assert exc.value.field == "limit"


def test_user_query_rejects_blank_city() -> None:
    with pytest.raises(DomainValidationError) as exc:
        make_query(city=" ")
    assert exc.value.field == "city"


# ---------- 可信度 ----------


@pytest.mark.parametrize(
    ("score", "expected"),
    [
        (0, "D"),
        (39, "D"),
        (40, "C"),
        (59, "C"),
        (60, "B"),
        (79, "B"),
        (80, "A"),
        (100, "A"),
    ],
)
def test_trust_level_boundaries(score: int, expected: str) -> None:
    assert trust_level_from_score(score).value == expected


@pytest.mark.parametrize("score", [-1, 101])
def test_trust_level_rejects_out_of_range(score: int) -> None:
    with pytest.raises(DomainValidationError):
        trust_level_from_score(score)


def test_trust_assessment_derives_level() -> None:
    assert TrustAssessment(score=80).level is TrustLevel.A


def test_trust_assessment_rejects_blank_reason() -> None:
    with pytest.raises(DomainValidationError):
        TrustAssessment(score=50, reasons=("",))


# ---------- EventSource ----------


def test_event_source_rejects_confidence_above_one() -> None:
    with pytest.raises(DomainValidationError) as exc:
        make_source(match_confidence=1.5)
    assert exc.value.field == "match_confidence"


def test_event_source_rejects_blank_id() -> None:
    with pytest.raises(DomainValidationError) as exc:
        make_source(source_id="")
    assert exc.value.field == "source_id"


# ---------- UserProfile ----------


def test_user_profile_exposes_interest_weights() -> None:
    profile = make_profile()
    assert profile.interest_weights == {"爵士": 0.8, "展览": 0.5}


def test_user_profile_rejects_duplicate_interest() -> None:
    with pytest.raises(DomainValidationError) as exc:
        make_profile(interests=(("爵士", 0.8), ("爵士", 0.5)))
    assert exc.value.field == "interests"


def test_user_profile_rejects_weight_above_one() -> None:
    with pytest.raises(DomainValidationError) as exc:
        make_profile(interests=(("爵士", 1.1),))
    assert exc.value.field == "interests"


def test_user_profile_rejects_invalid_radius() -> None:
    with pytest.raises(DomainValidationError) as exc:
        make_profile(default_radius_km=0)
    assert exc.value.field == "default_radius_km"


# ---------- RawRecord ----------


def test_content_hash_is_order_independent() -> None:
    assert compute_content_hash({"b": 2, "a": 1}) == compute_content_hash(
        {"a": 1, "b": 2}
    )


def test_content_hash_changes_when_content_changes() -> None:
    assert compute_content_hash({"a": 1}) != compute_content_hash({"a": 2})


def test_raw_record_rejects_naive_fetched_at() -> None:
    with pytest.raises(DomainValidationError) as exc:
        make_raw_record(fetched_at=datetime(2026, 11, 1, 12, 0))
    assert exc.value.field == "fetched_at"


def test_raw_record_rejects_non_dict_payload() -> None:
    with pytest.raises(DomainValidationError) as exc:
        make_raw_record(payload=["not", "a", "dict"])
    assert exc.value.field == "payload"


def test_raw_record_rejects_plain_string_status() -> None:
    with pytest.raises(DomainValidationError) as exc:
        make_raw_record(parse_status="parsed")
    assert exc.value.field == "parse_status"
