from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.application.search import DatabaseNotReadyError, search_events
from app.domain.enums import EventStatus, TrustLevel
from app.domain.geo import GeoPoint
from app.domain.models import Event, TimeWindow, compute_content_hash
from app.infra.db.connection import connect
from app.infra.db.migrate import migrate
from app.infra.db.repositories.event_repo import EventRepository
from tests.factories import (
    make_event,
    make_profile,
    make_query,
    make_raw_record,
    make_source,
)

CENTER = GeoPoint(23.1291, 113.2644)
# 纬度差 0.1 度 ≈ 11 公里，足够超出默认的 5 公里半径。
FAR_AWAY = GeoPoint(23.2291, 113.2644)

START = datetime(2026, 11, 15, 20, 0, tzinfo=timezone.utc)


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "search.db"
    migrate(path)
    return path


def _event(event_id: str, **overrides) -> Event:
    """构造一个能入库的活动：来源指向 raw-<id>。"""
    values = {
        "id": event_id,
        "title": f"活动 {event_id}",
        "sources": (
            make_source(
                source_id="seed",
                external_id=event_id,
                raw_record_id=f"raw-{event_id}",
                source_url=None,
            ),
        ),
    }
    values.update(overrides)
    return make_event(**values)


def _insert(db_path: Path, *events: Event) -> None:
    with closing(connect(db_path)) as conn:
        with conn:
            repo = EventRepository(conn)
            repo.ensure_source(source_id="seed", name="测试种子", kind="seed")
            for event in events:
                raw_id = event.sources[0].raw_record_id
                assert raw_id is not None
                payload = {"id": event.id, "title": event.title}
                repo.save(
                    event,
                    [
                        make_raw_record(
                            id=raw_id,
                            source_id="seed",
                            external_id=event.id,
                            payload=payload,
                            content_hash=compute_content_hash(payload),
                        )
                    ],
                )


def test_search_keeps_events_inside_radius(db_path: Path) -> None:
    _insert(db_path, _event("near"), _event("far", geo=FAR_AWAY))

    result = search_events(db_path, make_query())

    assert [item.event.id for item in result.items] == ["near"]
    assert result.stats.candidates == 2
    assert result.stats.excluded_distance == 1


def test_search_excludes_events_over_budget(db_path: Path) -> None:
    _insert(
        db_path,
        _event("cheap", is_free=False, price_min_cents=5000, price_max_cents=5000),
        _event("pricey", is_free=False, price_min_cents=30000, price_max_cents=30000),
    )

    result = search_events(db_path, make_query(budget_max_cents=20000))

    assert [item.event.id for item in result.items] == ["cheap"]
    assert result.stats.excluded_price == 1


def test_search_excludes_events_outside_time_window(db_path: Path) -> None:
    window = TimeWindow(
        start=datetime(2026, 11, 14, tzinfo=timezone.utc),
        end=datetime(2026, 11, 16, tzinfo=timezone.utc),
    )
    _insert(
        db_path,
        _event("inside", start_at=START, end_at=START + timedelta(hours=2)),
        _event(
            "outside",
            start_at=START + timedelta(days=5),
            end_at=START + timedelta(days=5, hours=2),
        ),
    )

    result = search_events(db_path, make_query(time_window=window))

    assert [item.event.id for item in result.items] == ["inside"]
    assert result.stats.excluded_time == 1


def test_search_excludes_inactive_events(db_path: Path) -> None:
    _insert(db_path, _event("gone", status=EventStatus.EXPIRED))

    result = search_events(db_path, make_query())

    assert result.items == ()
    assert result.stats.excluded_status == 1


def test_search_excludes_events_without_coordinates(db_path: Path) -> None:
    _insert(db_path, _event("no-geo", geo=None))

    result = search_events(db_path, make_query())

    assert result.items == ()
    assert result.stats.excluded_no_geo == 1


def test_search_ranks_matching_interest_first(db_path: Path) -> None:
    _insert(
        db_path,
        _event("food", tags=("美食",)),
        _event("jazz", tags=("爵士",)),
    )

    result = search_events(db_path, make_query(interests=("爵士",)))

    assert [item.event.id for item in result.items] == ["jazz", "food"]
    assert result.items[0].matched_tags == ("爵士",)
    assert result.items[1].matched_tags == ()


def test_search_respects_limit(db_path: Path) -> None:
    _insert(db_path, *[_event(f"e{i}") for i in range(3)])

    result = search_events(db_path, make_query(limit=2))

    assert len(result.items) == 2
    assert result.stats.matched == 3


def test_search_returns_empty_result_when_nothing_matches(db_path: Path) -> None:
    _insert(db_path, _event("far", geo=FAR_AWAY))

    result = search_events(db_path, make_query(radius_km=0.5))

    assert result.items == ()
    assert result.stats.matched == 0
    assert result.stats.excluded_distance == 1


def test_search_uses_profile_interests_when_query_has_none(db_path: Path) -> None:
    _insert(
        db_path,
        _event("jazz", tags=("爵士",)),
        _event("food", tags=("美食",)),
    )
    profile = make_profile(interests=(("美食", 1.0),))

    result = search_events(db_path, make_query(interests=()), profile=profile)

    assert result.items[0].event.id == "food"


def test_search_rejects_missing_database(tmp_path: Path) -> None:
    with pytest.raises(DatabaseNotReadyError):
        search_events(tmp_path / "missing.db", make_query())


def test_search_rejects_database_without_tables(tmp_path: Path) -> None:
    empty = tmp_path / "empty.db"
    empty.touch()

    with pytest.raises(DatabaseNotReadyError):
        search_events(empty, make_query())


def test_repository_rebuilds_domain_objects(db_path: Path) -> None:
    _insert(
        db_path,
        _event(
            "jazz",
            tags=("演出", "爵士"),
            trust=None,
        ),
    )

    with closing(connect(db_path)) as conn:
        events = EventRepository(conn).list_city_events("广州")

    assert len(events) == 1
    event = events[0]
    assert event.id == "jazz"
    assert event.tags == ("演出", "爵士")
    assert event.geo == CENTER
    assert event.sources[0].source_id == "seed"
    assert event.sources[0].raw_record_id == "raw-jazz"


def test_repository_restores_trust_assessment(db_path: Path) -> None:
    _insert(db_path, _event("trusted"))

    with closing(connect(db_path)) as conn:
        conn.execute(
            "UPDATE event SET trust_score = ?, trust_reasons_json = ? WHERE id = ?",
            (85, '["来源可靠", "多个渠道一致"]', "trusted"),
        )
        conn.commit()
        event = EventRepository(conn).list_city_events("广州")[0]

    assert event.trust is not None
    assert event.trust.score == 85
    assert event.trust.level is TrustLevel.A
    assert event.trust.reasons == ("来源可靠", "多个渠道一致")
