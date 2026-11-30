from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from app.application.enrichment import geocode_missing_events
from app.application.errors import LocationNotFoundError
from app.application.geocoding import GeocodeHit
from app.config import GUANGZHOU
from app.domain.geo import GeoPoint
from app.infra.db.connection import connect
from app.infra.db.migrate import migrate
from app.infra.db.repositories.event_repo import EventRepository
from tests.factories import make_event, make_raw_record, make_source

NOW = datetime(2026, 11, 18, 2, 0, tzinfo=timezone.utc)


class FakeGeocoder:
    provider = "fake"

    def __init__(self) -> None:
        self.calls: list[str] = []

    def geocode(self, text: str, *, city: str | None = None) -> GeocodeHit:
        self.calls.append(text)
        return GeocodeHit(
            point=GeoPoint(23.117, 113.321),
            formatted_address="广州市越秀区华乐路32号",
            district="越秀区",
        )


class FailingGeocoder:
    provider = "fake"

    def geocode(self, text: str, *, city: str | None = None) -> GeocodeHit:
        raise LocationNotFoundError("没找到")


def _save_event(db_path: Path, **overrides) -> None:
    conn = connect(db_path)
    try:
        with conn:
            repo = EventRepository(conn)
            repo.ensure_source(
                source_id="showstart-gz", name="秀动广州", kind="html"
            )
            raw = make_raw_record(
                id="raw-showstart-1",
                source_id="showstart-gz",
                external_id="291573",
            )
            source = make_source(
                source_id="showstart-gz",
                external_id="291573",
                raw_record_id="raw-showstart-1",
            )
            values = {
                "id": "showstart-gz-291573",
                "city": "广州",
                "geo": None,
                "address": None,
                "venue_name": "游声场FreeField",
                "sources": (source,),
            }
            values.update(overrides)
            repo.save(make_event(**values), [raw])
    finally:
        conn.close()


def _read_event(db_path: Path):
    conn = connect(db_path)
    try:
        return EventRepository(conn).get_event("showstart-gz-291573")
    finally:
        conn.close()


def test_fills_missing_coordinates(tmp_path: Path) -> None:
    db_path = tmp_path / "enrich.db"
    migrate(db_path)
    _save_event(db_path)
    geocoder = FakeGeocoder()

    result = geocode_missing_events(
        db_path, GUANGZHOU, geocoder=geocoder, pause_seconds=0
    )

    assert result.candidates == 1
    assert result.geocoded == 1
    assert result.failed == 0
    # 先试地址，没有地址就用场馆名。
    assert geocoder.calls == ["游声场FreeField"]

    event = _read_event(db_path)
    assert event is not None
    assert event.geo is not None
    assert event.geo.lat == 23.117
    assert event.address == "广州市越秀区华乐路32号"
    # 原来就有区县时不覆盖：补坐标只补空。
    assert event.district == "天河区"


def test_counts_failures_without_aborting(tmp_path: Path) -> None:
    db_path = tmp_path / "enrich.db"
    migrate(db_path)
    _save_event(db_path)

    result = geocode_missing_events(
        db_path, GUANGZHOU, geocoder=FailingGeocoder(), pause_seconds=0
    )

    assert result.candidates == 1
    assert result.geocoded == 0
    assert result.failed == 1
    assert _read_event(db_path).geo is None


def test_reports_unavailable_without_geocoder(tmp_path: Path) -> None:
    db_path = tmp_path / "enrich.db"
    migrate(db_path)
    _save_event(db_path)

    result = geocode_missing_events(db_path, GUANGZHOU, geocoder=None)

    assert result.unavailable is True
    assert result.candidates == 0
