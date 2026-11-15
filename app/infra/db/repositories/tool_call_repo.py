"""工具调用记录。

Agent 每一步调了什么、参数是什么、花了多久、成功还是失败，都写进 tool_call 表。
这是“可解释”和“可调试”的基础：出问题时能回放整条链路。
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4


class ToolCallRepository:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def record(
        self,
        *,
        step: int,
        tool_name: str,
        arguments: dict[str, Any],
        result_summary: str,
        status: str,
        latency_ms: int,
        tokens: int | None = None,
        session_id: str | None = None,
    ) -> str:
        call_id = f"tc-{uuid4().hex[:16]}"
        self.conn.execute(
            """INSERT INTO tool_call(
                id, session_id, step, tool_name, args_json,
                result_summary, latency_ms, tokens, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                call_id,
                session_id,
                step,
                tool_name,
                json.dumps(arguments, ensure_ascii=False, default=str),
                result_summary,
                latency_ms,
                tokens,
                status,
                datetime.now(timezone.utc).isoformat(timespec="seconds"),
            ),
        )
        return call_id
