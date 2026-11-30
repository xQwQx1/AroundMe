"""数据治理：不重新抓取，只重算或清掉已有数据。

可信度依赖“当前时间”（活动越来越近、信息越来越旧），
所以需要一个能单独重算的入口，而不是每次都重新导入。
另外，演示用的合成数据、已经结束的活动、重复的场地不该长期留在库里。
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

from app.domain.trust import assess_trust
from app.infra.db.connection import connect
from app.infra.db.repositories.event_repo import EventRepository

# 合成/演示来源：真实数据接上后，这些只用于测试和离线演示。
TEST_SOURCE_IDS: tuple[str, ...] = ("seed-gz", "manual-gz", "json-gz")


@dataclass(frozen=True)
class TrustReport:
    """一次重算的结果。distribution 是各等级的活动数量。"""

    total: int
    changed: int
    distribution: dict[str, int]


@dataclass(frozen=True)
class ExpireReport:
    """一次过期清理的结果。"""

    expired: int
    remaining_active: int


@dataclass(frozen=True)
class PurgeReport:
    """一次清理的结果：删掉了什么、还剩多少。"""

    test_events: int
    expired_events: int
    duplicate_venues: int
    orphan_raw_records: int
    remaining_events: int
    remaining_venues: int
    low_quality_events: int = 0


def expire_past_events(
    db_path: Path | str, *, now: datetime | None = None
) -> ExpireReport:
    """把已经结束的活动标成 expired。

    搜索只返回 active 的活动；不做这一步，过期活动会一直占着候选集，
    可信度里的“时效性”也会失真。
    """
    moment = now or datetime.now(timezone.utc)
    before = moment.isoformat(timespec="seconds")

    conn = connect(db_path)
    try:
        with conn:
            repo = EventRepository(conn)
            expired = repo.mark_expired(before)
            remaining = repo.count_active()
    finally:
        conn.close()

    return ExpireReport(expired=expired, remaining_active=remaining)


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


def purge_data(
    db_path: Path | str,
    *,
    test_source_ids: tuple[str, ...] = TEST_SOURCE_IDS,
) -> PurgeReport:
    """清掉不该留在库里的数据。

    三类：
    1. **合成数据**：来源全部是 seed/manual/json 的活动。真实源接上后它们只会干扰搜索；
    2. **已结束活动**：status = expired 的整条删除，而不只是标记，
       否则“活动详情”还能按 id 打开一条早就结束的活动；
    3. **重复场地**：同名同区的多条场地只留信息最全的一条
       （两个数据源抓到同一个地方时会这样）。

    原始记录是证据，但活动删掉后证据也没了归属，一并清掉，避免库越养越大。
    """
    conn = connect(db_path)
    try:
        with conn:
            placeholders = ",".join("?" * len(test_source_ids))
            test_rows = conn.execute(
                f"""SELECT e.id FROM event AS e
                    JOIN event_source AS es ON es.event_id = e.id
                    JOIN raw_record AS rr ON rr.id = es.raw_record_id
                    GROUP BY e.id
                    HAVING SUM(CASE WHEN rr.source_id NOT IN ({placeholders})
                                    THEN 1 ELSE 0 END) = 0""",
                list(test_source_ids),
            ).fetchall()
            test_ids = [row["id"] for row in test_rows]

            expired_cursor = conn.execute(
                "DELETE FROM event WHERE status = 'expired'"
            )
            expired_events = expired_cursor.rowcount

            # 审批表里的“某艺人等一行 N 人到某公司演出”是人员备案，不是活动名。
            # 早期版本会把整句当标题写进库，这里统一清掉。
            low_cursor = conn.execute(
                """DELETE FROM event
                   WHERE title LIKE '%等一行%'
                      OR title LIKE '%一行%人%'
                      OR (title LIKE '关于%艺人%' AND title NOT LIKE '%《%')
                      OR (title LIKE '%到%演出%'
                          AND title NOT LIKE '%《%'
                          AND title NOT LIKE '%》%')
                      OR (title LIKE '%艺人%' AND title LIKE '%演出%'
                          AND title NOT LIKE '%《%'
                          AND title NOT LIKE '%》%')"""
            )
            low_quality = low_cursor.rowcount

            for event_id in test_ids:
                conn.execute("DELETE FROM event WHERE id = ?", (event_id,))

            orphan_cursor = conn.execute(
                """DELETE FROM raw_record
                   WHERE id NOT IN (SELECT raw_record_id FROM event_source)"""
            )
            orphan = orphan_cursor.rowcount

            duplicates = _purge_duplicate_venues(conn)

            remaining_events = conn.execute(
                "SELECT COUNT(*) AS n FROM event"
            ).fetchone()["n"]
            remaining_venues = conn.execute(
                "SELECT COUNT(*) AS n FROM venue"
            ).fetchone()["n"]
    finally:
        conn.close()

    return PurgeReport(
        test_events=len(test_ids),
        expired_events=expired_events,
        duplicate_venues=duplicates,
        orphan_raw_records=orphan,
        remaining_events=int(remaining_events),
        remaining_venues=int(remaining_venues),
        low_quality_events=low_quality,
    )


def _purge_duplicate_venues(conn) -> int:
    """同名同区的场地只留一条，返回删掉的数量。

    打分：信息越全越优先；同分时优先地图数据（字段更规范）。
    """
    rows = conn.execute(
        "SELECT id, name, district, address, tel, source_id FROM venue"
    ).fetchall()

    best: dict[tuple[str, str], tuple[int, str]] = {}
    for row in rows:
        key = (row["name"], row["district"] or "")
        score = (
            (1 if row["address"] else 0)
            + (1 if row["tel"] else 0)
            + (1 if row["source_id"] == "tencent-poi" else 0)
        )
        current = best.get(key)
        if current is None or score > current[0]:
            best[key] = (score, row["id"])

    keep = {value[1] for value in best.values()}
    removed = 0
    for row in rows:
        if row["id"] not in keep:
            conn.execute("DELETE FROM venue WHERE id = ?", (row["id"],))
            removed += 1
    return removed
