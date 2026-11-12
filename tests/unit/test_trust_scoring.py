from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.domain.enums import SourceKind, TrustLevel
from app.domain.geo import GeoPoint
from app.domain.trust import assess_trust
from tests.factories import make_event, make_source, make_source_info

NOW = datetime(2026, 11, 12, 6, 0, tzinfo=timezone.utc)
GUANGZHOU_BBOX = (22.55, 112.95, 23.95, 114.05)

SEED = make_source_info(source_id="seed", reliability_prior=0.8)
MANUAL = make_source_info(
    source_id="manual", kind=SourceKind.MANUAL, reliability_prior=0.6
)
SOURCES = {"seed": SEED, "manual": MANUAL}


def _sparse_event():
    return make_event(trust=None)


def _complete_event():
    return make_event(
        trust=None,
        summary="完整简介",
        venue_name="广州大剧院",
        address="天河区珠江西路1号",
        geo=GeoPoint(23.1170, 113.3210),
        price_min_cents=180,
        price_max_cents=280,
        is_free=False,
        booking_url="https://example.com/book/1",
        organizer="广州大剧院",
        image_url="https://example.com/img/1.jpg",
    )


def test_future_event_with_one_source_is_grade_b() -> None:
    assessment = assess_trust(_sparse_event(), SOURCES, now=NOW)

    assert 60 <= assessment.score < 80
    assert assessment.level is TrustLevel.B


def test_complete_single_source_is_still_grade_b() -> None:
    # 字段全、来源可靠，但没有第二个来源印证，最高到 B。
    assessment = assess_trust(_complete_event(), SOURCES, now=NOW)

    assert assessment.score < 80
    assert assessment.level is TrustLevel.B


def test_corroboration_pushes_score_up() -> None:
    single = _complete_event()
    corroborated = make_event(
        trust=None,
        summary="完整简介",
        venue_name="广州大剧院",
        address="天河区珠江西路1号",
        geo=GeoPoint(23.1170, 113.3210),
        price_min_cents=180,
        price_max_cents=280,
        is_free=False,
        booking_url="https://example.com/book/1",
        organizer="广州大剧院",
        image_url="https://example.com/img/1.jpg",
        sources=(
            make_source(
                source_id="seed",
                external_id="a",
                raw_record_id="raw-a",
                source_url=None,
            ),
            make_source(
                source_id="manual",
                external_id="b",
                raw_record_id="raw-b",
                source_url=None,
            ),
        ),
    )

    one = assess_trust(single, SOURCES, now=NOW)
    two = assess_trust(corroborated, SOURCES, now=NOW)

    assert two.score > one.score
    assert two.level is TrustLevel.A


def test_missing_fields_lower_the_score() -> None:
    sparse = assess_trust(_sparse_event(), SOURCES, now=NOW)
    complete = assess_trust(_complete_event(), SOURCES, now=NOW)

    assert complete.score > sparse.score


def test_past_event_lowers_the_score() -> None:
    past = make_event(
        trust=None,
        start_at=NOW - timedelta(days=10),
        end_at=NOW - timedelta(days=9),
    )

    assert assess_trust(past, SOURCES, now=NOW).score < assess_trust(
        _sparse_event(), SOURCES, now=NOW
    ).score


def test_coordinates_outside_city_lower_the_score() -> None:
    far = make_event(trust=None, geo=GeoPoint(39.9042, 116.4074))

    inside = assess_trust(
        _sparse_event(), SOURCES, now=NOW, city_bbox=GUANGZHOU_BBOX
    )
    outside = assess_trust(far, SOURCES, now=NOW, city_bbox=GUANGZHOU_BBOX)

    assert outside.score < inside.score


def test_unknown_source_lowers_the_score() -> None:
    known = assess_trust(_sparse_event(), SOURCES, now=NOW)
    unknown = assess_trust(_sparse_event(), {}, now=NOW)

    assert unknown.score < known.score
    assert unknown.score < 60


def test_reasons_cover_all_six_signals() -> None:
    assessment = assess_trust(_sparse_event(), SOURCES, now=NOW)
    text = " ".join(assessment.reasons)

    assert len(assessment.reasons) == 6
    for keyword in ("来源权威性", "字段完整度", "跨源印证", "时效性", "一致性", "抽取置信度"):
        assert keyword in text


def test_score_always_within_bounds() -> None:
    for event in (_sparse_event(), _complete_event()):
        score = assess_trust(event, SOURCES, now=NOW).score
        assert 0 <= score <= 100
