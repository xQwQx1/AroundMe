"""数据源健康与熔断。

判定规则：
- 看最近 3 次导入记录，从最新往回数，连续失败几次；
- 连续失败达到 3 次，且最后一次失败还在冷却期内 → 熔断打开，暂时跳过这个源；
- 冷却期过了 → 半开，允许再试一次。成功就恢复，失败就继续熔断。

为什么要有冷却期？否则一个坏掉的源每次导入都白等一次超时。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.infra.db.connection import connect

FAILURE_THRESHOLD = 3
COOLDOWN = timedelta(minutes=5)
RECENT_RUNS = 3


@dataclass(frozen=True)
class SourceHealth:
    source_id: str
    last_ok_at: datetime | None
    last_run_at: datetime | None
    consecutive_failures: int
    last_error: str | None
    is_open: bool


def load_health(
    db_path: Path | str, *, now: datetime | None = None
) -> dict[str, SourceHealth]:
    """读所有源的健康状态。数据库不存在时返回空字典。"""
    path = Path(db_path)
    if not path.exists():
        return {}

    moment = now or datetime.now(timezone.utc)
    conn = connect(path)
    try:
        source_rows = conn.execute("SELECT id, last_ok_at FROM source").fetchall()
        run_rows = conn.execute(
            """SELECT source_id, started_at, error
               FROM ingestion_run
               ORDER BY started_at DESC, rowid DESC"""
        ).fetchall()
    finally:
        conn.close()

    grouped: dict[str, list] = {}
    for row in run_rows:
        grouped.setdefault(row["source_id"], []).append(row)

    health: dict[str, SourceHealth] = {}
    for row in source_rows:
        source_id = row["id"]
        runs = grouped.get(source_id, [])[:RECENT_RUNS]

        failures = 0
        for run in runs:
            if run["error"] is None:
                break
            failures += 1

        last_run_at = _parse(runs[0]["started_at"]) if runs else None
        last_error = runs[0]["error"] if runs else None
        is_open = (
            failures >= FAILURE_THRESHOLD
            and last_run_at is not None
            and moment - last_run_at < COOLDOWN
        )

        health[source_id] = SourceHealth(
            source_id=source_id,
            last_ok_at=_parse(row["last_ok_at"]) if row["last_ok_at"] else None,
            last_run_at=last_run_at,
            consecutive_failures=failures,
            last_error=last_error,
            is_open=is_open,
        )

    return health


def should_skip(state: SourceHealth) -> bool:
    """熔断打开时跳过这个源；冷却期过了会自动放行。"""
    return state.is_open


def _parse(value: str) -> datetime:
    moment = datetime.fromisoformat(value)
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
