from __future__ import annotations

from app.api.health import check_health
from app.application.ingest import ingest_seed
from app.config import Settings
from app.infra.db.migrate import migrate


def _settings(db_path) -> Settings:
    return Settings(_env_file=None, database_path=db_path)


def test_missing_database_is_degraded(tmp_path) -> None:
    result = check_health(_settings(tmp_path / "missing.db"))

    assert result.status == "degraded"
    assert result.database == "missing"
    assert result.event_count == 0


def test_migrated_empty_database_is_ok(tmp_path) -> None:
    db_path = tmp_path / "empty.db"
    migrate(db_path)

    result = check_health(_settings(db_path))

    assert result.status == "ok"
    assert result.database == "ok"
    assert result.event_count == 0
    assert result.schema_version == "002_ingestion_merged"


def test_seeded_database_reports_event_count(tmp_path) -> None:
    db_path = tmp_path / "seeded.db"
    migrate(db_path)
    ingest_seed(db_path)

    result = check_health(_settings(db_path))

    assert result.status == "ok"
    assert result.event_count == 30
