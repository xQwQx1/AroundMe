from __future__ import annotations

import pytest

from app.sources.seed import SEED_SOURCE_ID, load_seed_records


def test_loads_thirty_records() -> None:
    assert len(load_seed_records()) == 30


def test_first_record_fields() -> None:
    record = load_seed_records()[0]
    event = record.event

    assert event.id == "seed-001"
    assert event.city == "广州"
    assert event.tags == ("爵士", "演出", "夜晚")
    assert event.price_min_cents == 18000
    assert event.price_max_cents == 28000
    assert event.geo is not None
    assert event.sources[0].source_id == SEED_SOURCE_ID
    assert event.sources[0].raw_record_id == record.raw.id


def test_custom_source_id_is_used_everywhere() -> None:
    record = load_seed_records(source_id="manual-gz")[0]

    assert record.raw.source_id == "manual-gz"
    assert record.raw.id.startswith("raw-manual-gz-")
    assert record.event.sources[0].source_id == "manual-gz"


def test_every_record_has_source_geo_and_ordered_times() -> None:
    for record in load_seed_records():
        assert record.event.sources
        assert record.event.geo is not None
        assert record.event.start_at.tzinfo is not None
        if record.event.end_at is not None:
            assert record.event.end_at > record.event.start_at


def test_free_events_have_zero_price() -> None:
    for record in load_seed_records():
        if record.event.is_free:
            assert record.event.price_min_cents == 0
            assert record.event.price_max_cents in (0, None)


def test_bad_row_reports_line_number(tmp_path) -> None:
    csv_path = tmp_path / "bad.csv"
    csv_path.write_text(
        "event_id,title,start_at,city,price_min_yuan,is_free,tags\n"
        "seed-x,坏数据,not-a-date,广州,0,true,测试\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="第 2 行"):
        load_seed_records(csv_path)


def test_tags_are_deduplicated(tmp_path) -> None:
    csv_path = tmp_path / "tags.csv"
    csv_path.write_text(
        "event_id,title,start_at,city,price_min_yuan,is_free,tags\n"
        "seed-y,测试,2026-11-14T20:00:00+08:00,广州,0,true,爵士|爵士|演出\n",
        encoding="utf-8",
    )

    record = load_seed_records(csv_path)[0]
    assert record.event.tags == ("爵士", "演出")
