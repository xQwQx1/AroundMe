"""只读查询：活动详情、来源列表、标签列表。

和 search.py 一样，这一层负责“开连接、调仓储、关连接”，
让 API 层完全看不到 SQL 和连接管理。
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from app.application.errors import DatabaseNotReadyError
from app.domain.models import Event, SourceSummary, TagSummary
from app.infra.db.connection import connect
from app.infra.db.repositories.event_repo import EventRepository


@contextmanager
def _repository(db_path: Path | str) -> Iterator[EventRepository]:
    """打开一个只读用的仓储，确保连接一定被关闭。"""
    path = Path(db_path)
    if not path.exists():
        raise DatabaseNotReadyError(f"数据库不存在：{path}")

    conn = connect(path)
    try:
        yield EventRepository(conn)
    except sqlite3.Error as exc:
        # 文件存在但没建表，也会走到这里。
        raise DatabaseNotReadyError("数据库尚未初始化，请先运行 init-db") from exc
    finally:
        conn.close()


def get_event(db_path: Path | str, event_id: str) -> Event | None:
    with _repository(db_path) as repo:
        return repo.get_event(event_id)


def list_sources(db_path: Path | str) -> list[SourceSummary]:
    with _repository(db_path) as repo:
        return repo.list_sources()


def list_tags(db_path: Path | str) -> list[TagSummary]:
    with _repository(db_path) as repo:
        return repo.list_tags()
