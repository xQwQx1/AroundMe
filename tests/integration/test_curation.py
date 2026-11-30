from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.application.curation import (
    expire_past_events,
    purge_data,
    refresh_trust,
)
from app.application.ingest import ingest_seed
from app.application.search import search_events
from app.domain.geo import GeoPoint
from app.domain.models import UserQuery
from app.domain.venue import Venue
from app.infra.db.connection import connect
from app.infra.db.migrate import migrate
from app.infra.db.repositories.venue_repo import VenueRepository

NOW = datetime(2026, 11, 12, 6, 0, tzinfo=timezone.utc)
LATER = datetime(2027, 1, 1, 0, 0, tzinfo=timezone.utc)
GUANGZHOU_BBOX = (22.55, 112.95, 23.95, 114.05)


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "curation.db"
    migrate(path)
    ingest_seed(path, now=NOW, city_bbox=GUANGZHOU_BBOX)
    return path


def _status_count(db_path: Path, status: str) -> int:
    with closing(connect(db_path)) as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM event WHERE status = ?", (status,)
        ).fetchone()
    return int(row["n"])


def test_future_events_are_not_expired(db_path: Path) -> None:
    report = expire_past_events(db_path, now=NOW)

    assert report.expired == 0
    assert report.remaining_active == 30
    assert _status_count(db_path, "expired") == 0


def test_past_events_are_marked_expired(db_path: Path) -> None:
    report = expire_past_events(db_path, now=LATER)

    assert report.expired == 30
    assert report.remaining_active == 0
    assert _status_count(db_path, "expired") == 30


def test_expired_events_disappear_from_search(db_path: Path) -> None:
    expire_past_events(db_path, now=LATER)

    query = UserQuery(
        center=GeoPoint(23.1291, 113.2644),
        city="广州",
        radius_km=50,
        limit=10,
    )
    result = search_events(db_path, query, now=LATER)

    assert result.items == ()
    assert result.stats.candidates == 30
    assert result.stats.excluded_status == 30


def test_expiry_is_idempotent(db_path: Path) -> None:
    first = expire_past_events(db_path, now=LATER)
    second = expire_past_events(db_path, now=LATER)

    assert first.expired == 30
    assert second.expired == 0


def test_trust_can_be_recomputed_after_expiry(db_path: Path) -> None:
    expire_past_events(db_path, now=LATER)

    report = refresh_trust(db_path, now=LATER, city_bbox=GUANGZHOU_BBOX)

    assert report.total == 30
    assert sum(report.distribution.values()) == 30


def test_purge_removes_synthetic_and_expired_events(db_path: Path) -> None:
    expire_past_events(db_path, now=LATER)

    report = purge_data(db_path)

    assert report.test_events == 30
    assert report.expired_events == 30
    assert report.remaining_events == 0
    with closing(connect(db_path)) as conn:
        rows = conn.execute("SELECT COUNT(*) AS n FROM event").fetchone()
        assert rows["n"] == 0


def test_purge_keeps_real_events(db_path: Path) -> None:
    # 主种子之外再放一条“真实来源”的活动，清理不能连它一起删。
    with closing(connect(db_path)) as conn:
        with conn:
            conn.execute(
                """INSERT INTO source(id, name, kind, reliability_prior, enabled,
                                      config_json, created_at)
                   VALUES ('gzlib', '广州图书馆', 'html', 0.9, 1, '{}', ?)""",
                ("2026-11-01T00:00:00+00:00",),
            )
            conn.execute(
                """INSERT INTO raw_record(id, source_id, fetched_at, payload_json,
                                          content_hash, parse_status, created_at)
                   VALUES ('raw-real', 'gzlib', ?, '{}', 'h1', 'parsed', ?)""",
                ("2026-11-01T00:00:00+00:00", "2026-11-01T00:00:00+00:00"),
            )
            conn.execute(
                """INSERT INTO event(id, title, start_at, city, status,
                                     first_seen_at, last_seen_at)
                   VALUES ('gzlib-1', '真实活动', ?, '广州', 'active', ?, ?)""",
                (
                    "2026-12-01T12:00:00+00:00",
                    "2026-11-01T00:00:00+00:00",
                    "2026-11-01T00:00:00+00:00",
                ),
            )
            conn.execute(
                """INSERT INTO event_source(event_id, raw_record_id, is_primary)
                   VALUES ('gzlib-1', 'raw-real', 1)"""
            )

    report = purge_data(db_path)

    assert report.remaining_events == 1
    with closing(connect(db_path)) as conn:
        row = conn.execute("SELECT id FROM event").fetchone()
        assert row["id"] == "gzlib-1"


def test_purge_removes_personnel_style_titles(db_path: Path) -> None:
    with closing(connect(db_path)) as conn:
        with conn:
            conn.execute(
                """INSERT INTO event(id, title, start_at, city, status,
                                     first_seen_at, last_seen_at)
                   VALUES ('x-1', '某艺人到某公司演出', ?, '广州', 'active', ?, ?)""",
                (
                    "2026-12-01T12:00:00+00:00",
                    "2026-11-01T00:00:00+00:00",
                    "2026-11-01T00:00:00+00:00",
                ),
            )

    report = purge_data(db_path)

    assert report.low_quality_events >= 1
    with closing(connect(db_path)) as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM event WHERE id = 'x-1'"
        ).fetchone()
    assert row["n"] == 0


def test_purge_merges_duplicate_venues(db_path: Path) -> None:
    with closing(connect(db_path)) as conn:
        with conn:
            repo = VenueRepository(conn)
            repo.ensure_source(source_id="seed-venues", name="种子场地", kind="seed")
            repo.ensure_source(source_id="tencent-poi", name="地图场地", kind="api")
            for venue_id, source_id, address in (
                ("seed-venues-1", "seed-venues", None),
                ("tencent-poi-1", "tencent-poi", "广州市越秀区某路1号"),
            ):
                repo.upsert(
                    Venue(
                        id=venue_id,
                        name="人民公园",
                        city="广州",
                        category="公园",
                        geo=GeoPoint(23.13, 113.26),
                        source_id=source_id,
                        external_id="1",
                        address=address,
                        district="越秀区",
                    )
                )

    report = purge_data(db_path)

    assert report.duplicate_venues == 1
    with closing(connect(db_path)) as conn:
        rows = conn.execute("SELECT id FROM venue").fetchall()
        assert [row["id"] for row in rows] == ["tencent-poi-1"]
