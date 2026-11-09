"""SQLite 连接管理。

SQLite 是一个单文件数据库，适合个人项目和本地演示。
这里统一设置几个关键 PRAGMA，避免每个调用方各写一遍。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from app.config import PROJECT_ROOT

DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "aroundme.db"


def connect(
    db_path: Path | str = DEFAULT_DB_PATH,
    *,
    isolation_level: str | None = "",
) -> sqlite3.Connection:
    """打开数据库连接。

    isolation_level 传 None 时进入自动提交模式，由调用方自己 BEGIN/COMMIT；
    迁移器需要这种模式来保证“一个迁移文件一个事务”。
    """
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(path, isolation_level=isolation_level)

    # 查询结果可以用 row["列名"] 访问，比下标可读。
    conn.row_factory = sqlite3.Row

    # SQLite 默认不检查外键，必须每个连接单独打开。
    conn.execute("PRAGMA foreign_keys = ON")

    # WAL 模式：读写可以并发，适合“一边抓数据一边查”。
    conn.execute("PRAGMA journal_mode = WAL")

    # 数据库被占用时最多等 5 秒，而不是立刻报错。
    conn.execute("PRAGMA busy_timeout = 5000")

    return conn
