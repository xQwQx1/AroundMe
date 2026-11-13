"""应用层异常。

放在单独模块里，避免应用层内部互相 import 才能拿到异常类型。
"""

from __future__ import annotations


class DatabaseNotReadyError(RuntimeError):
    """数据库文件不存在，或者还没建表。需要先运行 init-db。"""
