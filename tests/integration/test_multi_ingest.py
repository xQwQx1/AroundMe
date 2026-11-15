from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.application.multi_ingest import ingest_all
from app.application.source_health import load_health
from app.config import Settings
from app.domain.models import compute_content_hash
from app.infra.db.connection import connect
from app.infra.db.migrate import migrate
from app.infra.db.repositories.ingestion_repo import IngestionRunRepository
from app.sources.registry import SourceDefinition
from app.sources.seed import SeedRecord
from tests.factories import make_event, make_raw_record, make_source

NOW = datetime(2026, 11, 12, 6, 0, tzinfo=timezone.utc)


@dataclass(frozen=True)
class FakeAdapter:
    source_id: str
    records: list[SeedRecord]
    error: Exception | None = None

    def fetch(self, *, now: datetime | None = None) -> list[SeedRecord]:
        if self.error is not None:
            raise self.error
        return list(self.records)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    db_path = tmp_path / "multi.db"
    migrate(db_path)
    return Settings(_env_file=None, database_path=db_path)


def _record(source_id: str, index: int, offset: int = 0) -> SeedRecord:
    event_id = f"{source_id}-{index}"
    raw_id = f"raw-{source_id}-{index}"
    payload = {"id": event_id}

    event = make_event(
        id=event_id,
        title=f"活动 {event_id}",
        start_at=NOW + timedelta(days=offset + index * 3 + 2),
        end_at=None,
        sources=(
            make_source(
                source_id=source_id,
                external_id=event_id,
                raw_record_id=raw_id,
                source_url=None,
            ),
        ),
    )
    raw = make_raw_record(
        id=raw_id,
        source_id=source_id,
        external_id=event_id,
        payload=payload,
        content_hash=compute_content_hash(payload),
    )
    return SeedRecord(raw=raw, event=event)


def _definition(
    source_id: str,
    records: list[SeedRecord] | None = None,
    error: Exception | None = None,
) -> SourceDefinition:
    return SourceDefinition(
        id=source_id,
        name=source_id,
        kind="api",
        reliability_prior=0.5,
        adapter=FakeAdapter(source_id, records or [], error),
    )


def _count(settings: Settings, table: str) -> int:
    with closing(connect(settings.database_path)) as conn:
        return conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"]


def test_ingests_all_sources(settings: Settings) -> None:
    sources = [
        _definition("alpha", [_record("alpha", 0), _record("alpha", 1)]),
        _definition("beta", [_record("beta", 0, offset=6)]),
    ]

    report = ingest_all(settings, sources=sources, now=NOW)

    assert [item.status for item in report.outcomes] == ["ok", "ok"]
    assert report.accepted == 3
    assert report.failed == 0
    assert _count(settings, "event") == 3


def test_one_failing_source_does_not_block_others(settings: Settings) -> None:
    sources = [
        _definition("good", [_record("good", 0)]),
        _definition("bad", error=RuntimeError("boom")),
    ]

    report = ingest_all(settings, sources=sources, now=NOW)

    statuses = {item.source_id: item.status for item in report.outcomes}
    assert statuses == {"good": "ok", "bad": "failed"}
    assert _count(settings, "event") == 1

    with connect(settings.database_path) as conn:
        row = conn.execute(
            "SELECT error FROM ingestion_run WHERE source_id = 'bad'"
        ).fetchone()
    assert row is not None
    assert "boom" in row["error"]


def test_circuit_opens_after_three_failures(settings: Settings) -> None:
    sources = [_definition("bad", error=RuntimeError("boom"))]

    for _ in range(3):
        report = ingest_all(settings, sources=sources, now=NOW)
        assert report.outcomes[0].status == "failed"

    report = ingest_all(settings, sources=sources, now=NOW)

    assert report.outcomes[0].status == "skipped"
    assert "连续失败" in report.outcomes[0].error


def test_circuit_closes_after_cooldown(settings: Settings) -> None:
    long_ago = NOW - timedelta(minutes=10)
    with connect(settings.database_path) as conn:
        with conn:
            conn.execute(
                """INSERT OR IGNORE INTO source(
                       id, name, kind, reliability_prior, enabled, config_json, created_at
                   ) VALUES ('bad', 'bad', 'api', 0.5, 1, '{}', ?)""",
                (long_ago.isoformat(timespec="seconds"),),
            )
            runs = IngestionRunRepository(conn)
            for _ in range(3):
                run_id = runs.start("bad", now=long_ago)
                runs.finish(run_id, error="boom", now=long_ago)

    health = load_health(settings.database_path, now=NOW)["bad"]

    assert health.consecutive_failures == 3
    assert health.is_open is False
