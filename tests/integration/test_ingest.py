from __future__ import annotations

from contextlib import closing

from app.application.ingest import IngestResult, ingest_seed
from app.infra.db.connection import connect
from app.infra.db.migrate import migrate


def test_ingest_all_seed_records(tmp_path) -> None:
    db_path = tmp_path / "ingest.db"
    migrate(db_path)

    result = ingest_seed(db_path)

    assert result == IngestResult(fetched=30, accepted=30, skipped=0)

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

    assert ingest_seed(db_path).accepted == 30

    second = ingest_seed(db_path)
    assert second == IngestResult(fetched=30, accepted=0, skipped=30)

    with closing(connect(db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) AS n FROM event").fetchone()["n"] == 30
