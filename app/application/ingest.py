"""种子数据导入编排。

流程：读 CSV → 构造 RawRecord / Event → 写库。
整个批次放在一个事务里：要么全部成功，要么全部回滚。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from app.infra.db.connection import connect
from app.infra.db.repositories.event_repo import EventRepository
from app.sources.seed import SEED_SOURCE_ID, load_seed_records


@dataclass(frozen=True)
class IngestResult:
    fetched: int
    accepted: int
    skipped: int


def ingest_seed(
    db_path: Path | str,
    csv_path: Path | str | None = None,
) -> IngestResult:
    records = load_seed_records(csv_path)

    conn = connect(db_path)
    try:
        with conn:
            repo = EventRepository(conn)
            repo.ensure_source(
                source_id=SEED_SOURCE_ID,
                name="广州种子数据",
                kind="seed",
                reliability_prior=0.8,
            )

            accepted = 0
            for record in records:
                if repo.save(record.event, [record.raw]):
                    accepted += 1

        skipped = len(records) - accepted
    finally:
        conn.close()

    return IngestResult(
        fetched=len(records),
        accepted=accepted,
        skipped=skipped,
    )
