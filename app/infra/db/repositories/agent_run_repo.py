"""Agent 每轮运行的轨迹记录。

chat_message 只存对话文本，这张表补上“这轮怎么跑的”：
用了几个工具、几步、多少 token、有没有重规划、花了多久。
`python -m app.cli eval-agent --from-log` 就是回放这些记录。
"""

from __future__ import annotations

import sqlite3
import uuid
from datetime import datetime, timedelta, timezone


class AgentRunRepository:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def record(
        self,
        *,
        question: str,
        answer: str,
        mode: str,
        steps: int = 0,
        tokens: int = 0,
        tool_calls: int = 0,
        replans: int = 0,
        stopped_reason: str | None = None,
        latency_ms: int | None = None,
        session_id: str | None = None,
        now: datetime | None = None,
    ) -> str:
        run_id = uuid.uuid4().hex
        self.conn.execute(
            """INSERT INTO agent_run(
                   id, session_id, question, answer, mode, steps, tokens,
                   tool_calls, replans, stopped_reason, latency_ms, created_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                run_id,
                session_id,
                question,
                answer,
                mode,
                int(steps),
                int(tokens),
                int(tool_calls),
                int(replans),
                stopped_reason,
                latency_ms,
                (now or datetime.now(timezone.utc)).isoformat(timespec="seconds"),
            ),
        )
        return run_id

    def recent(
        self, *, limit: int = 20, since_days: int | None = None
    ) -> list[dict]:
        sql = "SELECT * FROM agent_run"
        params: list[object] = []
        if since_days is not None:
            cutoff = datetime.now(timezone.utc) - timedelta(days=since_days)
            sql += " WHERE created_at >= ?"
            params.append(cutoff.isoformat(timespec="seconds"))
        sql += " ORDER BY created_at DESC, rowid DESC LIMIT ?"
        params.append(limit)

        rows = self.conn.execute(sql, params).fetchall()
        return [dict(row) for row in rows]

    def count(self) -> int:
        row = self.conn.execute("SELECT COUNT(*) AS n FROM agent_run").fetchone()
        return int(row["n"])
