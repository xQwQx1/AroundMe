from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta, timezone

from app.application.curation import refresh_trust
from app.application.ingest import IngestResult, ingest_csv, ingest_seed
from app.infra.db.connection import connect
from app.infra.db.migrate import migrate
from app.sources.seed import ALT_CSV_PATH, SEED_CSV_PATH

NOW = datetime(2026, 11, 12, 6, 0, tzinfo=timezone.utc)
GUANGZHOU_BBOX = (22.55, 112.95, 23.95, 114.05)


def _ingest_main(db_path, now=NOW) -> IngestResult:
    return ingest_csv(
        db_path,
        SEED_CSV_PATH,
        source_id="seed-gz",
        source_name="广州种子数据",
        kind="seed",
        reliability_prior=0.8,
        now=now,
        city_bbox=GUANGZHOU_BBOX,
    )


def _ingest_alt(db_path, now=NOW) -> IngestResult:
    return ingest_csv(
        db_path,
        ALT_CSV_PATH,
        source_id="manual-gz",
        source_name="广州活动补充",
        kind="manual",
        reliability_prior=0.6,
        now=now,
        city_bbox=GUANGZHOU_BBOX,
    )


def test_ingest_all_seed_records(tmp_path) -> None:
    db_path = tmp_path / "ingest.db"
    migrate(db_path)

    result = ingest_seed(db_path, now=NOW, city_bbox=GUANGZHOU_BBOX)

    assert result == IngestResult(
        fetched=30, accepted=30, merged=0, filled=0, conflicts=0
    )

    with closing(connect(db_path)) as conn:
        counts = {
            table: conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"]
            for table in ("event", "event_source", "raw_record", "event_tag")
        }

    assert counts["event"] == 30
    assert counts["event_source"] == 30
    assert counts["raw_record"] == 30
    assert counts["event_tag"] > 30


def test_ingest_is_idempotent(tmp_path) -> None:
    db_path = tmp_path / "ingest.db"
    migrate(db_path)

    assert _ingest_main(db_path).accepted == 30

    # 第二次全部命中已有活动：不新增，走合并分支重算可信度。
    second = _ingest_main(db_path)
    assert second == IngestResult(
        fetched=30, accepted=0, merged=30, filled=0, conflicts=0
    )

    with closing(connect(db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) AS n FROM event").fetchone()["n"] == 30


def test_ingest_writes_trust_scores(tmp_path) -> None:
    db_path = tmp_path / "ingest.db"
    migrate(db_path)
    ingest_seed(db_path, now=NOW, city_bbox=GUANGZHOU_BBOX)

    with closing(connect(db_path)) as conn:
        rows = conn.execute(
            "SELECT trust_score, trust_level, trust_reasons_json FROM event"
        ).fetchall()

    assert len(rows) == 30
    for row in rows:
        assert row["trust_score"] is not None
        assert row["trust_level"] in {"A", "B", "C", "D"}
        assert row["trust_reasons_json"] != "[]"


def test_second_source_merges_duplicates(tmp_path) -> None:
    db_path = tmp_path / "ingest.db"
    migrate(db_path)
    _ingest_main(db_path)

    result = _ingest_alt(db_path)

    # 补充来源 8 条：3 条和主种子重复，5 条是新的。
    assert result.fetched == 8
    assert result.accepted == 5
    assert result.merged == 3
    assert result.filled >= 1
    assert result.conflicts >= 1

    with closing(connect(db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) AS n FROM event").fetchone()["n"] == 35
        assert (
            conn.execute("SELECT COUNT(*) AS n FROM event_source").fetchone()["n"]
            == 38
        )
        assert (
            conn.execute("SELECT COUNT(*) AS n FROM raw_record").fetchone()["n"] == 38
        )


def test_merged_event_keeps_canonical_fields_and_gains_evidence(tmp_path) -> None:
    db_path = tmp_path / "ingest.db"
    migrate(db_path)
    _ingest_main(db_path)
    _ingest_alt(db_path)

    with closing(connect(db_path)) as conn:
        event = conn.execute(
            """SELECT title, price_min_cents, price_max_cents, trust_score
               FROM event WHERE id = 'seed-001'"""
        ).fetchone()
        evidence = conn.execute(
            "SELECT COUNT(*) AS n FROM event_source WHERE event_id = 'seed-001'"
        ).fetchone()["n"]
        tags = {
            row["tag"]
            for row in conn.execute(
                "SELECT tag FROM event_tag WHERE event_id = 'seed-001'"
            ).fetchall()
        }

    assert event["title"] == "广州爵士周末：三重奏现场"
    assert event["price_min_cents"] == 18000
    assert event["price_max_cents"] == 28000
    assert evidence == 2
    assert "现场" in tags
    # 两个独立来源印证，可信度升到 A。
    assert event["trust_score"] >= 80


def test_refresh_trust_is_stable_at_the_same_moment(tmp_path) -> None:
    db_path = tmp_path / "ingest.db"
    migrate(db_path)
    ingest_seed(db_path, now=NOW, city_bbox=GUANGZHOU_BBOX)

    report = refresh_trust(db_path, now=NOW, city_bbox=GUANGZHOU_BBOX)

    assert report.total == 30
    assert report.changed == 0
    assert sum(report.distribution.values()) == 30


def test_refresh_trust_updates_when_time_passes(tmp_path) -> None:
    db_path = tmp_path / "ingest.db"
    migrate(db_path)
    ingest_seed(db_path, now=NOW, city_bbox=GUANGZHOU_BBOX)

    later = NOW + timedelta(days=60)
    report = refresh_trust(db_path, now=later, city_bbox=GUANGZHOU_BBOX)

    assert report.changed == 30
    assert report.distribution["A"] == 0
    assert report.distribution["C"] + report.distribution["D"] > 0
