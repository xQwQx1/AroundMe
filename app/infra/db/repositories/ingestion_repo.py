"""导入运行记录：每次抓一个源，都留一条可查的痕迹。

用途有三：
1. 源健康页：最近成功时间、连续失败次数；
2. 熔断：连续失败太多就先跳过这个源；
3. 复盘：某天数据不对，能查是哪次导入、报了什么错。
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from uuid import uuid4


class IngestionRunRepository:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def start(self, source_id: str, *, now: datetime | None = None) -> str:
        run_id = f"run-{uuid4().hex[:16]}"
        self.conn.execute(
            """INSERT INTO ingestion_run(id, source_id, started_at)
               VALUES (?, ?, ?)""",
            (run_id, source_id, _iso(now)),
        )
        return run_id

    def finish(
        self,
        run_id: str,
        *,
        fetched: int = 0,
        accepted: int = 0,
        merged: int = 0,
        error: str | None = None,
        now: datetime | None = None,
    ) -> None:
        self.conn.execute(
            """UPDATE ingestion_run
               SET finished_at = ?, fetched = ?, accepted = ?, merged = ?,
                   rejected = ?, error = ?
               WHERE id = ?""",
            (
                _iso(now),
                fetched,
                accepted,
                merged,
                max(0, fetched - accepted - merged),
                error,
                run_id,
            ),
        )

    def touch_source_ok(self, source_id: str, *, now: datetime | None = None) -> None:
        self.conn.execute(
            "UPDATE source SET last_ok_at = ? WHERE id = ?",
            (_iso(now), source_id),
        )

    def recent(self, *, limit_per_source: int = 3) -> list[sqlite3.Row]:
        """按时间倒序取最近的运行记录，供健康检查分组。"""
        return self.conn.execute(
            """SELECT source_id, started_at, finished_at, fetched, accepted,
                      merged, error
               FROM ingestion_run
               ORDER BY started_at DESC, rowid DESC"""
        ).fetchall()


def _iso(value: datetime | None) -> str:
    moment = value or datetime.now(timezone.utc)
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")
