from __future__ import annotations

from contextlib import closing
from dataclasses import replace

import pytest

from app.infra.db.connection import connect
from app.infra.db.migrate import migrate
from app.infra.db.repositories.event_repo import EventRepository
from app.sources.seed import SEED_SOURCE_ID, load_seed_records


def _prepare(db_path):
    conn = connect(db_path)
    repo = EventRepository(conn)
    repo.ensure_source(
        source_id=SEED_SOURCE_ID,
        name="广州种子数据",
        kind="seed",
        reliability_prior=0.8,
    )
    return conn, repo


def test_save_writes_event_raw_and_links(tmp_path) -> None:
    db_path = tmp_path / "repo.db"
    migrate(db_path)
    record = load_seed_records()[0]

    with closing(connect(db_path)) as conn:
        repo = EventRepository(conn)
        repo.ensure_source(
            source_id=SEED_SOURCE_ID,
            name="广州种子数据",
            kind="seed",
            reliability_prior=0.8,
        )

        with conn:
            assert repo.save(record.event, [record.raw]) is True

        assert repo.count() == 1

        row = repo.get(record.event.id)
        assert row is not None
        assert row["title"] == record.event.title
        assert row["city"] == "广州"
        assert row["start_at"].endswith("+00:00")

        assert set(repo.tags_for(record.event.id)) == set(record.event.tags)

        link = conn.execute(
            """SELECT raw_record_id, is_primary
               FROM event_source WHERE event_id = ?""",
            (record.event.id,),
        ).fetchone()
        assert link is not None
        assert link["raw_record_id"] == record.raw.id
        assert link["is_primary"] == 1

        raw_count = conn.execute("SELECT COUNT(*) AS n FROM raw_record").fetchone()
        assert raw_count["n"] == 1


def test_save_is_idempotent(tmp_path) -> None:
    db_path = tmp_path / "repo.db"
    migrate(db_path)
    record = load_seed_records()[0]

    with closing(connect(db_path)) as conn:
        repo = EventRepository(conn)
        repo.ensure_source(
            source_id=SEED_SOURCE_ID,
            name="广州种子数据",
            kind="seed",
            reliability_prior=0.8,
        )

        with conn:
            assert repo.save(record.event, [record.raw]) is True
            assert repo.save(record.event, [record.raw]) is False

        assert repo.count() == 1
        link_count = conn.execute(
            "SELECT COUNT(*) AS n FROM event_source"
        ).fetchone()
        assert link_count["n"] == 1


def test_save_requires_event_id(tmp_path) -> None:
    db_path = tmp_path / "repo.db"
    migrate(db_path)
    record = load_seed_records()[0]

    with closing(connect(db_path)) as conn:
        repo = EventRepository(conn)
        repo.ensure_source(
            source_id=SEED_SOURCE_ID,
            name="广州种子数据",
            kind="seed",
            reliability_prior=0.8,
        )

        with pytest.raises(ValueError, match="event.id"):
            repo.save(replace(record.event, id=None), [record.raw])


def test_save_requires_raw_records(tmp_path) -> None:
    db_path = tmp_path / "repo.db"
    migrate(db_path)
    record = load_seed_records()[0]

    with closing(connect(db_path)) as conn:
        repo = EventRepository(conn)
        repo.ensure_source(
            source_id=SEED_SOURCE_ID,
            name="广州种子数据",
            kind="seed",
            reliability_prior=0.8,
        )

        with pytest.raises(ValueError, match="原始记录"):
            repo.save(record.event, [])
