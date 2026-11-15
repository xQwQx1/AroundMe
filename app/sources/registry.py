"""数据源注册表。

新增一个来源，只需要在这里加一条定义，导入流程不用改。
每条定义说明：它是谁、多可信、从哪拿数据。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Protocol

from app.config import PROJECT_ROOT
from app.sources.json_feed import JsonFeedSource
from app.sources.seed import (
    ALT_CSV_PATH,
    SEED_CSV_PATH,
    SEED_SOURCE_ID,
    SeedRecord,
    load_seed_records,
)

MANUAL_SOURCE_ID = "manual-gz"
JSON_SOURCE_ID = "json-gz"
JSON_FEED_PATH = PROJECT_ROOT / "data" / "seed" / "guangzhou_events_extra.json"


class SourceAdapter(Protocol):
    """所有数据源适配器都长这样：给一个时间，返回解析好的记录。"""

    source_id: str

    def fetch(self, *, now: datetime | None = None) -> list[SeedRecord]: ...


@dataclass(frozen=True)
class CsvSource:
    source_id: str
    path: Path

    def fetch(self, *, now: datetime | None = None) -> list[SeedRecord]:
        return load_seed_records(self.path, now=now, source_id=self.source_id)


@dataclass(frozen=True)
class SourceDefinition:
    id: str
    name: str
    kind: str
    reliability_prior: float
    adapter: SourceAdapter
    enabled: bool = True


def default_sources() -> list[SourceDefinition]:
    return [
        SourceDefinition(
            id=SEED_SOURCE_ID,
            name="广州种子数据",
            kind="seed",
            reliability_prior=0.8,
            adapter=CsvSource(SEED_SOURCE_ID, SEED_CSV_PATH),
        ),
        SourceDefinition(
            id=MANUAL_SOURCE_ID,
            name="广州活动补充",
            kind="manual",
            reliability_prior=0.6,
            adapter=CsvSource(MANUAL_SOURCE_ID, ALT_CSV_PATH),
        ),
        SourceDefinition(
            id=JSON_SOURCE_ID,
            name="JSON Feed 示例",
            kind="api",
            reliability_prior=0.7,
            adapter=JsonFeedSource(JSON_SOURCE_ID, JSON_FEED_PATH),
        ),
    ]
