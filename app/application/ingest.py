"""数据导入编排：写库、去重合并、可信度打分。

流程：
1. 解析 CSV；字段校验在加载器里完成。
2. 每个来源一个事务：先存原始证据，再判断是否与已有活动重复。
3. 重复就合并（补空字段、挂新来源、并标签），否则新建一条活动。
4. 每条活动都按“当前时间”重算可信度。

为什么先存原始记录再判断重复？因为原始记录是证据，无论最终合并到哪条活动，
它都必须留下来。丢掉证据就没法回溯“这条结论是从哪来的”。
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

from app.domain.dedup import find_duplicate, merge_events
from app.domain.trust import assess_trust
from app.infra.db.connection import connect
from app.infra.db.repositories.event_repo import EventRepository
from app.infra.db.repositories.ingestion_repo import IngestionRunRepository
from app.sources.seed import (
    SEED_CSV_PATH,
    SEED_SOURCE_ID,
    SeedRecord,
    load_seed_records,
)


@dataclass(frozen=True)
class IngestResult:
    fetched: int
    accepted: int
    merged: int
    filled: int = 0
    conflicts: int = 0


def ingest_seed(
    db_path: Path | str,
    csv_path: Path | str | None = None,
    *,
    now: datetime | None = None,
    city_bbox: tuple[float, float, float, float] | None = None,
) -> IngestResult:
    """导入主种子 CSV（测试和健康检查用这个便捷入口）。"""
    return ingest_csv(
        db_path,
        csv_path if csv_path is not None else SEED_CSV_PATH,
        source_id=SEED_SOURCE_ID,
        source_name="广州种子数据",
        kind="seed",
        reliability_prior=0.8,
        now=now,
        city_bbox=city_bbox,
    )


def ingest_csv(
    db_path: Path | str,
    csv_path: Path | str,
    *,
    source_id: str,
    source_name: str,
    kind: str,
    reliability_prior: float,
    now: datetime | None = None,
    city_bbox: tuple[float, float, float, float] | None = None,
) -> IngestResult:
    """导入任意一份 CSV 来源。"""
    seen_at = now or datetime.now(timezone.utc)
    records = load_seed_records(csv_path, now=seen_at, source_id=source_id)
    return ingest_records(
        db_path,
        records,
        source_id=source_id,
        source_name=source_name,
        kind=kind,
        reliability_prior=reliability_prior,
        now=seen_at,
        city_bbox=city_bbox,
    )


def ingest_records(
    db_path: Path | str,
    records: list[SeedRecord],
    *,
    source_id: str,
    source_name: str,
    kind: str,
    reliability_prior: float,
    now: datetime,
    city_bbox: tuple[float, float, float, float] | None = None,
) -> IngestResult:
    """把一批已解析的记录写进数据库。整批一个事务。

    事务里同时写一条 ingestion_run：
    成功时记录新增/合并数量，失败时整批回滚（失败的 run 由编排层补记）。
    """
    conn = connect(db_path)
    try:
        with conn:
            repo = EventRepository(conn)
            runs = IngestionRunRepository(conn)
            repo.ensure_source(
                source_id=source_id,
                name=source_name,
                kind=kind,
                reliability_prior=reliability_prior,
            )
            run_id = runs.start(source_id, now=now)
            profiles = repo.source_profiles()
            existing = repo.list_all_events()

            accepted = 0
            merged = 0
            filled = 0
            conflicts = 0

            for record in records:
                incoming = record.event
                match = find_duplicate(incoming, existing)

                if match is None:
                    accepted += 1
                    trusted = replace(
                        incoming,
                        trust=assess_trust(
                            incoming, profiles, now=now, city_bbox=city_bbox
                        ),
                    )
                    repo.save(trusted, [record.raw])
                    existing.append(trusted)
                    continue

                merged += 1
                outcome = merge_events(match.event, incoming)
                merged_event = replace(
                    outcome.event,
                    trust=assess_trust(
                        outcome.event, profiles, now=now, city_bbox=city_bbox
                    ),
                )
                # 新证据挂到已有活动上；原始记录先落库，外键才成立。
                repo.attach_evidence(
                    merged_event.id, incoming.sources, [record.raw]
                )
                repo.update_event(merged_event)
                repo.add_tags(merged_event.id, merged_event.tags)

                filled += len(outcome.filled_fields)
                conflicts += len(outcome.conflicts)
                existing[existing.index(match.event)] = merged_event

            runs.finish(
                run_id,
                fetched=len(records),
                accepted=accepted,
                merged=merged,
                now=now,
            )
            runs.touch_source_ok(source_id, now=now)
    finally:
        conn.close()

    return IngestResult(
        fetched=len(records),
        accepted=accepted,
        merged=merged,
        filled=filled,
        conflicts=conflicts,
    )
