"""数据库迁移。

规则：
- migrations/ 下的 .sql 文件按文件名排序执行，文件名就是版本号。
- 执行过的版本记录在 schema_version 表里，重复运行不会重复执行。
- 每个文件一个事务：要么全部成功，要么全部回滚。
- SQL 文件里一条语句以分号结尾；一行放多条语句会在执行时报错，这是有意的。
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from app.config import PROJECT_ROOT
from app.infra.db.connection import connect

MIGRATIONS_DIR = PROJECT_ROOT / "migrations"


def migrate(
    db_path: Path | str,
    migrations_dir: Path | str | None = None,
) -> list[str]:
    """执行所有未应用的迁移，返回本次实际执行的版本列表。"""
    directory = Path(migrations_dir) if migrations_dir is not None else MIGRATIONS_DIR
    files = sorted(directory.glob("*.sql"))
    if not files:
        raise FileNotFoundError(f"没有找到迁移文件：{directory}")

    applied: list[str] = []
    conn = connect(db_path, isolation_level=None)
    try:
        _ensure_schema_version(conn)
        done = _applied_versions(conn)

        for path in files:
            version = path.stem
            if version in done:
                continue

            statements = _split_statements(path.read_text(encoding="utf-8"))
            if not statements:
                raise ValueError(f"迁移文件为空：{path.name}")

            conn.execute("BEGIN IMMEDIATE")
            try:
                for statement in statements:
                    conn.execute(statement)
                conn.execute(
                    "INSERT INTO schema_version(version, applied_at) VALUES (?, ?)",
                    (version, _now_iso()),
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise

            applied.append(version)
    finally:
        conn.close()

    return applied


def _ensure_schema_version(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_version (
            version TEXT PRIMARY KEY,
            applied_at TEXT NOT NULL
        )
        """
    )
    conn.commit()


def _applied_versions(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute("SELECT version FROM schema_version").fetchall()
    return {row["version"] for row in rows}


def _split_statements(script: str) -> list[str]:
    """把 SQL 文件切成单条语句。

    sqlite3.complete_statement 会判断“当前缓冲区是不是一条完整语句”，
    能正确处理字符串里的分号和注释。
    """
    statements: list[str] = []
    buffer = ""
    for line in script.splitlines(keepends=True):
        buffer += line
        if sqlite3.complete_statement(buffer):
            statement = buffer.strip()
            if statement:
                statements.append(statement)
            buffer = ""

    if buffer.strip():
        raise ValueError("迁移文件末尾有不完整的 SQL 语句")

    return statements


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
