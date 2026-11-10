"""AroundMe 命令行入口。"""

from __future__ import annotations

import argparse

from app.application.ingest import ingest_seed
from app.config import get_settings
from app.infra.db.migrate import migrate


def _init_db() -> int:
    settings = get_settings()
    applied = migrate(settings.database_path)

    if applied:
        print(f"已执行迁移：{', '.join(applied)}")
    else:
        print("数据库已是最新版本，无需迁移")
    print(f"数据库：{settings.database_path}")
    return 0


def _seed() -> int:
    settings = get_settings()
    migrate(settings.database_path)
    result = ingest_seed(settings.database_path)

    print(
        f"读取 {result.fetched} 条，新增 {result.accepted} 条，"
        f"跳过 {result.skipped} 条"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="aroundme")
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("init-db", help="创建数据库并执行所有迁移")
    subparsers.add_parser("seed", help="导入广州种子数据")

    args = parser.parse_args(argv)
    if args.command == "init-db":
        return _init_db()
    if args.command == "seed":
        return _seed()

    parser.error(f"未知命令：{args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
