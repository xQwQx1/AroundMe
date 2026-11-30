"""健康检查。

检查三件事：数据库文件在不在、表结构版本是多少、活动有多少条。
数据库不可用时返回 degraded，而不是让整个接口 500。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from app.api.schemas import HealthResponse
from app.config import Settings
from app.infra.db.connection import connect


def check_health(settings: Settings) -> HealthResponse:
    db_path = Path(settings.database_path)
    base = {
        "app": settings.app_name,
        "version": settings.app_version,
        "city": settings.city.name,
        "city_code": settings.city.code,
    }

    if not db_path.exists():
        return HealthResponse(
            status="degraded",
            database="missing",
            event_count=0,
            schema_version=None,
            detail="数据库文件不存在，请先运行 python -m app.cli init-db",
            **base,
        )

    try:
        conn = connect(db_path)
        try:
            version_row = conn.execute(
                "SELECT version FROM schema_version "
                "ORDER BY applied_at DESC, rowid DESC LIMIT 1"
            ).fetchone()
            count_row = conn.execute(
                "SELECT COUNT(*) AS n FROM event"
            ).fetchone()
            try:
                venue_row = conn.execute(
                    "SELECT COUNT(*) AS n FROM venue"
                ).fetchone()
                venue_count = int(venue_row["n"])
            except sqlite3.Error:
                venue_count = 0
        finally:
            conn.close()
    except sqlite3.Error as exc:
        return HealthResponse(
            status="degraded",
            database="error",
            event_count=0,
            schema_version=None,
            detail=f"数据库读取失败：{exc}",
            **base,
        )

    return HealthResponse(
        status="ok",
        database="ok",
        event_count=int(count_row["n"]),
        venue_count=venue_count,
        schema_version=version_row["version"] if version_row else None,
        **base,
    )
