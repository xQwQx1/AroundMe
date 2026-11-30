"""长期记忆仓储。

一条记忆 = (profile_id, kind, value)。同一个说法重复出现时不是插新行，
而是把 hits + 1、confidence 往上抬一点：说过三次的“喜欢爵士”比说过一次的更可信。
"""

from __future__ import annotations

import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

KINDS = ("interest", "area", "budget", "habit", "note")


@dataclass(frozen=True)
class MemoryItem:
    id: str
    profile_id: str
    kind: str
    value: str
    confidence: float
    hits: int
    source: str
    updated_at: str


class MemoryRepository:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def upsert(
        self,
        profile_id: str,
        *,
        kind: str,
        value: str,
        confidence: float = 0.5,
        source: str = "chat",
        now: datetime | None = None,
    ) -> None:
        if kind not in KINDS:
            raise ValueError(f"未知记忆类型：{kind}")
        value = value.strip()
        if not value:
            return

        stamp = (now or datetime.now(timezone.utc)).isoformat(timespec="seconds")
        # 重复出现：hits + 1，置信度每次 +0.15，封顶 1.0。
        self.conn.execute(
            """INSERT INTO user_memory(
                   id, profile_id, kind, value, confidence, hits, source,
                   created_at, updated_at
               ) VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?)
               ON CONFLICT(profile_id, kind, value) DO UPDATE SET
                   hits = user_memory.hits + 1,
                   confidence = MIN(1.0, user_memory.confidence + 0.15),
                   updated_at = excluded.updated_at""",
            (
                uuid.uuid4().hex,
                profile_id,
                kind,
                value,
                float(confidence),
                source,
                stamp,
                stamp,
            ),
        )

    def list(self, profile_id: str, *, limit: int = 12) -> list[MemoryItem]:
        rows = self.conn.execute(
            """SELECT * FROM user_memory
               WHERE profile_id = ?
               ORDER BY confidence DESC, hits DESC, updated_at DESC
               LIMIT ?""",
            (profile_id, limit),
        ).fetchall()
        return [
            MemoryItem(
                id=row["id"],
                profile_id=row["profile_id"],
                kind=row["kind"],
                value=row["value"],
                confidence=float(row["confidence"]),
                hits=int(row["hits"]),
                source=row["source"],
                updated_at=row["updated_at"],
            )
            for row in rows
        ]
