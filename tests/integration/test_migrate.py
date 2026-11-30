from __future__ import annotations

import sqlite3
from contextlib import closing

import pytest

from app.infra.db.connection import connect
from app.infra.db.migrate import migrate

EXPECTED_TABLES = {
    "source",
    "raw_record",
    "event",
    "event_source",
    "event_tag",
    "user_profile",
    "search_session",
    "feedback",
    "ingestion_run",
    "tool_call",
    "geocode_cache",
    "venue",
    "chat_message",
    "agent_run",
    "chat_summary",
    "user_memory",
    "schema_version",
}

ALL_VERSIONS = [
    "001_init",
    "002_ingestion_merged",
    "003_geocode_cache",
    "004_venues",
    "005_chat",
    "006_memory",
]


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "test.db"


def _table_names(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    return {row["name"] for row in rows}


def _index_names(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'").fetchall()
    return {row["name"] for row in rows}


def test_migrate_creates_all_tables(db_path) -> None:
    applied = migrate(db_path)
    assert applied == ALL_VERSIONS

    with closing(connect(db_path)) as conn:
        assert EXPECTED_TABLES <= _table_names(conn)


def test_migrate_creates_indexes(db_path) -> None:
    migrate(db_path)
    with closing(connect(db_path)) as conn:
        indexes = _index_names(conn)
        assert "idx_event_status_start" in indexes
        assert "idx_event_city_district_start" in indexes
        assert "uq_event_source_primary" in indexes


def test_migrate_is_idempotent(db_path) -> None:
    assert migrate(db_path) == ALL_VERSIONS
    assert migrate(db_path) == []

    with closing(connect(db_path)) as conn:
        rows = conn.execute("SELECT version FROM schema_version").fetchall()
        assert [row["version"] for row in rows] == ALL_VERSIONS


def test_migrate_records_applied_at(db_path) -> None:
    migrate(db_path)
    with closing(connect(db_path)) as conn:
        row = conn.execute(
            "SELECT version, applied_at FROM schema_version WHERE version = '001_init'"
        ).fetchone()
        assert row["version"] == "001_init"
        assert "T" in row["applied_at"]


def test_foreign_keys_are_enforced(db_path) -> None:
    migrate(db_path)
    with closing(connect(db_path)) as conn:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO event_source(event_id, raw_record_id) VALUES (?, ?)",
                ("missing-event", "missing-raw-record"),
            )
        conn.rollback()


def test_event_rejects_inverted_price_range(db_path) -> None:
    migrate(db_path)
    with closing(connect(db_path)) as conn:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO event(
                    id, title, start_at, city,
                    price_min_cents, price_max_cents,
                    first_seen_at, last_seen_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "event-1",
                    "测试活动",
                    "2026-11-15T12:00:00+00:00",
                    "广州",
                    1000,
                    500,
                    "2026-11-01T00:00:00+00:00",
                    "2026-11-01T00:00:00+00:00",
                ),
            )
        conn.rollback()


def test_failed_migration_rolls_back(tmp_path) -> None:
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    (migrations / "001_ok.sql").write_text(
        "CREATE TABLE ok (id TEXT PRIMARY KEY);",
        encoding="utf-8",
    )
    (migrations / "002_bad.sql").write_text(
        "CREATE TABLE bad (id TEXT PRIMARY KEY);\n"
        "INSERT INTO missing_table VALUES (1);",
        encoding="utf-8",
    )
    db_path = tmp_path / "rollback.db"

    with pytest.raises(sqlite3.OperationalError):
        migrate(db_path, migrations_dir=migrations)

    with closing(connect(db_path)) as conn:
        tables = _table_names(conn)
        assert "ok" in tables
        assert "bad" not in tables

        versions = [
            row["version"]
            for row in conn.execute("SELECT version FROM schema_version")
        ]
        assert versions == ["001_ok"]
