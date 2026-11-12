"""数据治理：不重新抓取，只重算已有数据。

可信度依赖“当前时间”（活动越来越近、信息越来越旧），
所以需要一个能单独重算的入口，而不是每次都重新导入。
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

from app.domain.trust import assess_trust
from app.infra.db.connection import connect
from app.infra.db.repositories.event_repo import EventRepository


@dataclass(frozen=True)
class TrustReport:
    """一次重算的结果。distribution 是各等级的活动数量。"""

    total: int
    changed: int
    distribution: dict[str, int]


def refresh_trust(
    db_path: Path | str,
    *,
    now: datetime | None = None,
    city_bbox: tuple[float, float, float, float] | None = None,
) -> TrustReport:
    """重算全部活动的可信度，只写回分数变了的那些。"""
    moment = now or datetime.now(timezone.utc)

    conn = connect(db_path)
    try:
        with conn:
            repo = EventRepository(conn)
            profiles = repo.source_profiles()
            events = repo.list_all_events()

            changed = 0
            distribution = {"A": 0, "B": 0, "C": 0, "D": 0}

            for event in events:
                assessment = assess_trust(
                    event, profiles, now=moment, city_bbox=city_bbox
                )
                distribution[assessment.level.value] += 1
                if event.trust is None or event.trust.score != assessment.score:
                    repo.update_event(replace(event, trust=assessment))
                    changed += 1
    finally:
        conn.close()

    return TrustReport(
        total=len(events),
        changed=changed,
        distribution=distribution,
    )
