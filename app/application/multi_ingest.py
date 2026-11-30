"""多源导入编排：并发抓取 → 逐个落库 → 失败隔离 → 熔断。

为什么要并发？网络请求是慢的，三个源串行就是三倍等待。
为什么落库要串行？SQLite 同一时刻只有一个写者，并发写只会互相等锁。

所以：**抓取并发，写入串行**。这是这一层最重要的设计。
"""

from __future__ import annotations

import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, replace
from datetime import datetime, timezone

from app.application.ingest import ingest_records
from app.application.source_health import load_health, should_skip
from app.config import Settings
from app.infra.db.connection import connect
from app.infra.db.repositories.event_repo import EventRepository
from app.infra.db.repositories.ingestion_repo import IngestionRunRepository
from app.sources.registry import SourceDefinition, default_sources
from app.sources.seed import SeedRecord

FETCH_TIMEOUT_SECONDS = 45.0
MAX_WORKERS = 4


@dataclass(frozen=True)
class SourceOutcome:
    source_id: str
    status: str  # ok | failed | skipped
    fetched: int = 0
    accepted: int = 0
    merged: int = 0
    error: str | None = None
    duration_ms: int = 0


@dataclass(frozen=True)
class MultiIngestReport:
    outcomes: tuple[SourceOutcome, ...]

    @property
    def accepted(self) -> int:
        return sum(item.accepted for item in self.outcomes)

    @property
    def failed(self) -> int:
        return sum(1 for item in self.outcomes if item.status == "failed")


def ingest_all(
    settings: Settings,
    *,
    sources: list[SourceDefinition] | None = None,
    now: datetime | None = None,
) -> MultiIngestReport:
    moment = now or datetime.now(timezone.utc)
    definitions = [
        item
        for item in (
            sources
            if sources is not None
            else default_sources(
                include_live=settings.enable_live_sources,
                library_max_pages=settings.library_max_pages,
                include_demo=settings.enable_demo_sources,
            )
        )
        if item.enabled
    ]

    health = load_health(settings.database_path, now=moment)
    outcomes: list[SourceOutcome] = []
    ready: list[SourceDefinition] = []

    for definition in definitions:
        state = health.get(definition.id)
        if state is not None and should_skip(state):
            outcomes.append(
                SourceOutcome(
                    source_id=definition.id,
                    status="skipped",
                    error=f"连续失败 {state.consecutive_failures} 次，冷却后再试",
                )
            )
            continue
        ready.append(definition)

    batches = _fetch_all(ready, moment) if ready else {}

    for definition in ready:
        started = time.perf_counter()
        outcome = _ingest_one(
            settings, definition, batches.get(definition.id), moment
        )
        outcomes.append(
            replace(
                outcome,
                duration_ms=int((time.perf_counter() - started) * 1000),
            )
        )

    return MultiIngestReport(outcomes=tuple(outcomes))


def _fetch_all(
    definitions: list[SourceDefinition], moment: datetime
) -> dict[str, list[SeedRecord] | Exception]:
    """并发抓取。任何一个源抛异常，都只影响它自己。"""
    results: dict[str, list[SeedRecord] | Exception] = {}

    with ThreadPoolExecutor(max_workers=min(MAX_WORKERS, len(definitions))) as pool:
        futures = {
            pool.submit(_fetch, definition, moment): definition
            for definition in definitions
        }
        done, pending = wait(futures, timeout=FETCH_TIMEOUT_SECONDS)

        for future in done:
            definition = futures[future]
            try:
                results[definition.id] = future.result()
            except Exception as exc:  # noqa: BLE001 - 隔离单个源的任何失败
                results[definition.id] = exc

        for future in pending:
            future.cancel()
            results[futures[future].id] = TimeoutError(
                f"抓取超过 {FETCH_TIMEOUT_SECONDS:g} 秒"
            )

    return results


def _fetch(
    definition: SourceDefinition, moment: datetime
) -> list[SeedRecord]:
    return definition.adapter.fetch(now=moment)


def _ingest_one(
    settings: Settings,
    definition: SourceDefinition,
    batch: list[SeedRecord] | Exception | None,
    moment: datetime,
) -> SourceOutcome:
    if isinstance(batch, Exception):
        _record_failure(settings, definition, str(batch), moment)
        return SourceOutcome(
            source_id=definition.id, status="failed", error=str(batch)
        )

    if batch is None:
        _record_failure(settings, definition, "没有拿到数据", moment)
        return SourceOutcome(
            source_id=definition.id, status="failed", error="没有拿到数据"
        )

    try:
        result = ingest_records(
            settings.database_path,
            batch,
            source_id=definition.id,
            source_name=definition.name,
            kind=definition.kind,
            reliability_prior=definition.reliability_prior,
            now=moment,
            city_bbox=settings.city.bbox,
        )
    except Exception as exc:  # noqa: BLE001 - 一个源写入失败不拖垮整批
        _record_failure(settings, definition, str(exc), moment)
        return SourceOutcome(
            source_id=definition.id, status="failed", error=str(exc)
        )

    return SourceOutcome(
        source_id=definition.id,
        status="ok",
        fetched=result.fetched,
        accepted=result.accepted,
        merged=result.merged,
    )


def _record_failure(
    settings: Settings,
    definition: SourceDefinition,
    message: str,
    moment: datetime,
) -> None:
    """失败的运行也要留一条记录，否则熔断没有依据。"""
    try:
        conn = connect(settings.database_path)
    except sqlite3.Error:
        return

    try:
        with conn:
            EventRepository(conn).ensure_source(
                source_id=definition.id,
                name=definition.name,
                kind=definition.kind,
                reliability_prior=definition.reliability_prior,
            )
            runs = IngestionRunRepository(conn)
            run_id = runs.start(definition.id, now=moment)
            runs.finish(run_id, error=message[:500], now=moment)
    except sqlite3.Error:
        pass
    finally:
        conn.close()
