from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.domain.dedup import (
    compare_events,
    find_duplicate,
    merge_events,
    normalize_title,
    title_similarity,
)
from app.domain.geo import GeoPoint
from tests.factories import make_event, make_source

START = datetime(2026, 11, 15, 20, 0, tzinfo=timezone.utc)
FAR_AWAY = GeoPoint(23.2291, 113.2644)


# ---------- 标题归一化 ----------


def test_normalize_title_drops_punctuation_and_spaces() -> None:
    assert normalize_title("广州爵士夜：三重奏 Live!") == "广州爵士夜三重奏live"


def test_title_similarity_is_one_for_identical_text() -> None:
    assert title_similarity("广州爵士夜", "广州爵士夜") == 1.0


def test_title_similarity_is_low_for_unrelated_text() -> None:
    assert title_similarity("广州爵士夜", "天河咖啡工作坊") < 0.3


# ---------- 硬门槛 ----------


def test_identical_events_match() -> None:
    match = find_duplicate(make_event(id="b"), [make_event(id="a")])

    assert match is not None
    assert match.score > 0.95


def test_different_city_never_matches() -> None:
    left = make_event(id="a")
    right = make_event(id="b", city="深圳")

    assert compare_events(left, right) is None


def test_far_apart_in_time_never_matches() -> None:
    left = make_event(id="a")
    right = make_event(id="b", start_at=START + timedelta(days=2), end_at=None)

    assert compare_events(left, right) is None


def test_far_apart_in_space_never_matches() -> None:
    left = make_event(id="a")
    right = make_event(id="b", geo=FAR_AWAY)

    assert compare_events(left, right) is None


def test_different_venue_without_geo_never_matches() -> None:
    left = make_event(id="a", geo=None, venue_name="天河体育馆")
    right = make_event(id="b", geo=None, venue_name="荔湾文化馆")

    assert compare_events(left, right) is None


def test_unrelated_titles_do_not_match() -> None:
    left = make_event(id="a", title="广州爵士夜")
    right = make_event(id="b", title="天河咖啡工作坊")

    assert find_duplicate(right, [left]) is None


# ---------- 软相似度 ----------


def test_title_prefix_difference_still_matches() -> None:
    left = make_event(id="a", title="广州爵士周末：三重奏现场")
    right = make_event(id="b", title="广州爵士周末 三重奏")

    match = find_duplicate(right, [left])

    assert match is not None
    assert match.score > 0.85


def test_short_title_contained_in_long_title_matches() -> None:
    left = make_event(id="a", title="广东省博物馆：海上丝绸之路特展")
    right = make_event(id="b", title="海上丝绸之路特展")

    match = find_duplicate(right, [left])

    assert match is not None
    assert match.score > 0.8


def test_match_returns_reasons() -> None:
    match = find_duplicate(make_event(id="b"), [make_event(id="a")])

    assert match is not None
    assert any("标题" in reason for reason in match.reasons)
    assert any("时间" in reason for reason in match.reasons)


# ---------- 合并 ----------


def test_merge_fills_blank_fields() -> None:
    canonical = make_event(id="a", summary="", booking_url=None, organizer=None)
    incoming = make_event(
        id="b",
        summary="来自另一个来源的简介",
        booking_url="https://example.com/b",
        organizer="主办方 B",
    )

    outcome = merge_events(canonical, incoming)

    assert outcome.event.summary == "来自另一个来源的简介"
    assert outcome.event.booking_url == "https://example.com/b"
    assert set(outcome.filled_fields) == {"summary", "booking_url", "organizer"}


def test_merge_keeps_existing_price_and_records_conflict() -> None:
    canonical = make_event(
        id="a", is_free=False, price_min_cents=180, price_max_cents=280
    )
    incoming = make_event(
        id="b", is_free=False, price_min_cents=200, price_max_cents=300
    )

    outcome = merge_events(canonical, incoming)

    assert outcome.event.price_min_cents == 180
    assert outcome.event.price_max_cents == 280
    assert "price" in outcome.conflicts


def test_merge_unions_tags_and_sources() -> None:
    canonical = make_event(
        id="a",
        tags=("爵士", "演出"),
        sources=(
            make_source(
                source_id="seed-gz",
                external_id="a",
                raw_record_id="raw-a",
                source_url=None,
            ),
        ),
    )
    incoming = make_event(
        id="b",
        tags=("演出", "现场"),
        sources=(
            make_source(
                source_id="manual-gz",
                external_id="b",
                raw_record_id="raw-b",
                source_url=None,
            ),
        ),
    )

    outcome = merge_events(canonical, incoming)

    assert outcome.event.tags == ("爵士", "演出", "现场")
    assert [source.raw_record_id for source in outcome.event.sources] == [
        "raw-a",
        "raw-b",
    ]


def test_merge_does_not_duplicate_same_source() -> None:
    event = make_event(
        id="a",
        sources=(
            make_source(
                source_id="seed-gz",
                external_id="a",
                raw_record_id="raw-a",
                source_url=None,
            ),
        ),
    )

    outcome = merge_events(event, event)

    assert len(outcome.event.sources) == 1


def test_merge_keeps_earliest_first_seen_and_latest_last_seen() -> None:
    early = START - timedelta(days=5)
    late = START + timedelta(days=1)
    canonical = make_event(id="a", first_seen_at=START, last_seen_at=START)
    incoming = make_event(id="b", first_seen_at=early, last_seen_at=late)

    outcome = merge_events(canonical, incoming)

    assert outcome.event.first_seen_at == early
    assert outcome.event.last_seen_at == late


def test_merge_keeps_canonical_id() -> None:
    outcome = merge_events(make_event(id="a"), make_event(id="b"))

    assert outcome.event.id == "a"
