"""AroundMe 命令行入口。"""

from __future__ import annotations

import argparse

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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="aroundme")
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("init-db", help="创建数据库并执行所有迁移")

    args = parser.parse_args(argv)
    if args.command == "init-db":
        return _init_db()

    parser.error(f"未知命令：{args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
