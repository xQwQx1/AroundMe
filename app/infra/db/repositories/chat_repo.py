"""对话记录仓储。"""

from __future__ import annotations

import sqlite3
import uuid
from datetime import datetime, timezone


class ChatRepository:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def append(self, session_id: str, role: str, content: str) -> None:
        self.conn.execute(
            """INSERT INTO chat_message(id, session_id, role, content, created_at)
               VALUES (?, ?, ?, ?, ?)""",
            (
                uuid.uuid4().hex,
                session_id,
                role,
                content,
                datetime.now(timezone.utc).isoformat(timespec="seconds"),
            ),
        )

    def recent(
        self, session_id: str, *, limit: int = 8
    ) -> list[dict[str, str]]:
        rows = self.conn.execute(
            """SELECT role, content FROM chat_message
               WHERE session_id = ?
               ORDER BY created_at DESC, rowid DESC
               LIMIT ?""",
            (session_id, limit),
        ).fetchall()
        # 查询是倒序取最近 N 条，回填给模型前再翻回时间顺序。
        return [
            {"role": row["role"], "content": row["content"]}
            for row in reversed(rows)
        ]

    def history(self, session_id: str, *, limit: int = 40) -> list[dict[str, str]]:
        """按时间正序取一个会话的文本历史（界面刷新后恢复对话用）。"""
        rows = self.conn.execute(
            """SELECT role, content FROM chat_message
               WHERE session_id = ?
               ORDER BY created_at DESC, rowid DESC
               LIMIT ?""",
            (session_id, limit),
        ).fetchall()
        return [
            {"role": row["role"], "content": row["content"]}
            for row in reversed(rows)
        ]

    def count(self, session_id: str) -> int:
        row = self.conn.execute(
            "SELECT COUNT(*) AS n FROM chat_message WHERE session_id = ?",
            (session_id,),
        ).fetchone()
        return int(row["n"])

    def summary(self, session_id: str) -> dict | None:
        """取会话摘要。没有就返回 None。"""
        row = self.conn.execute(
            "SELECT summary, covered_count, updated_at FROM chat_summary "
            "WHERE session_id = ?",
            (session_id,),
        ).fetchone()
        if row is None:
            return None
        return {
            "summary": row["summary"],
            "covered_count": int(row["covered_count"]),
            "updated_at": row["updated_at"],
        }

    def save_summary(
        self, session_id: str, summary: str, *, covered_count: int
    ) -> None:
        self.conn.execute(
            """INSERT INTO chat_summary(session_id, summary, covered_count, updated_at)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(session_id) DO UPDATE SET
                   summary = excluded.summary,
                   covered_count = excluded.covered_count,
                   updated_at = excluded.updated_at""",
            (
                session_id,
                summary,
                int(covered_count),
                datetime.now(timezone.utc).isoformat(timespec="seconds"),
            ),
        )

    def all_messages(self, session_id: str, *, limit: int = 200) -> list[dict]:
        """按时间正序取所有消息（摘要滚动用）。"""
        rows = self.conn.execute(
            """SELECT role, content FROM chat_message
               WHERE session_id = ?
               ORDER BY created_at ASC, rowid ASC
               LIMIT ?""",
            (session_id, limit),
        ).fetchall()
        return [{"role": row["role"], "content": row["content"]} for row in rows]
