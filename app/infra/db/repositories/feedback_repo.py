"""反馈仓储：记录行为，并汇总成画像和热度。"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from uuid import uuid4


class FeedbackRepository:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def record(
        self,
        *,
        profile_id: str,
        event_id: str,
        action: str,
        now: datetime | None = None,
    ) -> str:
        feedback_id = f"fb-{uuid4().hex[:16]}"
        moment = (now or datetime.now(timezone.utc)).isoformat(timespec="seconds")
        self.conn.execute(
            """INSERT INTO feedback(id, profile_id, event_id, action, created_at)
               VALUES (?, ?, ?, ?, ?)""",
            (feedback_id, profile_id, event_id, action, moment),
        )
        return feedback_id

    def latest_actions(self, profile_id: str) -> dict[str, str]:
        """每个活动最近一次反馈。用于新颖度降权。"""
        rows = self.conn.execute(
            """SELECT event_id, action FROM feedback
               WHERE profile_id = ?
               ORDER BY created_at, rowid""",
            (profile_id,),
        ).fetchall()
        return {row["event_id"]: row["action"] for row in rows}

    def popularity(self) -> dict[str, float]:
        """全局热度：收藏/去过记 2 分，点击记 1 分，归一化到 0-1。"""
        rows = self.conn.execute(
            """SELECT event_id,
                      SUM(CASE action
                              WHEN 'save' THEN 2.0
                              WHEN 'visit' THEN 2.0
                              WHEN 'click' THEN 1.0
                              ELSE 0.0
                          END) AS score
               FROM feedback
               GROUP BY event_id"""
        ).fetchall()

        scores = {row["event_id"]: float(row["score"]) for row in rows}
        top = max(scores.values(), default=0.0)
        if top <= 0:
            return {}
        return {event_id: score / top for event_id, score in scores.items()}
