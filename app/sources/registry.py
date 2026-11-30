"""数据源注册表。

新增一个来源，只需要在这里加一条定义，导入流程不用改。
每条定义说明：它是谁、多可信、从哪拿数据。

三个“实时”来源的分工：
- gzlib：广州图书馆，免费公共文化活动；
- showstart-gz：秀动广州，商业演出里的小型现场/剧场，带购票链接；
- gzwglj：市文广旅局每周的营业性演出审批表，广州商业演出的官方口径。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Protocol

from app.config import PROJECT_ROOT
from app.sources.gzwglj import GzwgljSource
from app.sources.gzwglj import SOURCE_ID as GZWGLJ_SOURCE_ID
from app.sources.gzwglj import SOURCE_NAME as GZWGLJ_SOURCE_NAME
from app.sources.gzlib import SOURCE_ID as GZLIB_SOURCE_ID
from app.sources.gzlib import SOURCE_NAME as GZLIB_SOURCE_NAME
from app.sources.gzlib import GzlibSource
from app.sources.json_feed import JsonFeedSource
from app.sources.seed import (
    ALT_CSV_PATH,
    SEED_CSV_PATH,
    SEED_SOURCE_ID,
    SeedRecord,
    load_seed_records,
)
from app.sources.showstart import SOURCE_ID as SHOWSTART_SOURCE_ID
from app.sources.showstart import SOURCE_NAME as SHOWSTART_SOURCE_NAME
from app.sources.showstart import ShowstartSource

MANUAL_SOURCE_ID = "manual-gz"
JSON_SOURCE_ID = "json-gz"
JSON_FEED_PATH = PROJECT_ROOT / "data" / "seed" / "guangzhou_events_extra.json"

# 场馆种子数据：没有地图 key 时也能展示“附近好去处”。
VENUE_SEED_SOURCE_ID = "seed-venues"
VENUE_SEED_PATH = PROJECT_ROOT / "data" / "seed" / "guangzhou_venues.csv"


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


def default_sources(
    *,
    include_live: bool = True,
    library_max_pages: int = 12,
    include_demo: bool = True,
) -> list[SourceDefinition]:
    """已注册的数据源。

    include_live=False 时只返回本地数据源：测试和离线环境不访问外网。
    include_demo=False 时不返回合成数据源：真实库不该混进“测试活动”。
    """
    sources: list[SourceDefinition] = []
    if include_demo:
        sources.extend(
            [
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
        )

    if include_live:
        sources.append(
            SourceDefinition(
                id=GZLIB_SOURCE_ID,
                name=GZLIB_SOURCE_NAME,
                kind="html",
                reliability_prior=0.9,
                adapter=GzlibSource(max_pages=library_max_pages),
            )
        )
        sources.append(
            SourceDefinition(
                id=SHOWSTART_SOURCE_ID,
                name=SHOWSTART_SOURCE_NAME,
                kind="html",
                reliability_prior=0.85,
                adapter=ShowstartSource(),
            )
        )
        sources.append(
            SourceDefinition(
                id=GZWGLJ_SOURCE_ID,
                name=GZWGLJ_SOURCE_NAME,
                kind="html",
                reliability_prior=0.95,
                adapter=GzwgljSource(),
            )
        )

    return sources
