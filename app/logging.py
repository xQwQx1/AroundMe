"""日志配置：控制台 + 轮转文件，每条日志带 request_id。

为什么要自己配：标准库 logging 默认只打到 stderr，没有格式、没有文件、
也没有办法把“同一个请求里的多条日志”串起来。这里补上三件事：

1. 固定格式：时间、级别、request_id、模块名、消息；
2. 轮转文件：单文件到上限就换一个，最多保留 N 个（磁盘占用有硬上限）；
3. request_id：每个 HTTP 请求一个短 id，同时写进响应头，方便对着日志排查。

日志只写“发生了什么”，不写密钥：Authorization 之类的东西永远不进日志。
"""

from __future__ import annotations

import logging
import os
import sys
import uuid
from contextvars import ContextVar, Token
from logging.handlers import RotatingFileHandler
from pathlib import Path

from app.config import Settings

# 一次请求内的日志共享同一个 id；不在请求里时是 "-"。
_request_id: ContextVar[str] = ContextVar("request_id", default="-")

_FORMAT = "%(asctime)s %(levelname)-7s [%(request_id)s] %(name)s: %(message)s"
_DATE_FORMAT = "%Y-%m-%dT%H:%M:%S%z"
_configured = False


class RequestIdFilter(logging.Filter):
    """把当前 request_id 塞进每条日志记录。"""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = _request_id.get()
        return True


def new_request_id() -> str:
    return uuid.uuid4().hex[:8]


def set_request_id(value: str) -> Token:
    return _request_id.set(value)


def reset_request_id(token: Token) -> None:
    _request_id.reset(token)


def get_request_id() -> str:
    return _request_id.get()


def configure_logging(settings: Settings) -> None:
    """进程内只配置一次；重复调用只更新级别。

    测试环境（AROUNDME_ENV=test）不写文件，避免测试在仓库里生成 logs/。
    """
    global _configured

    level = getattr(logging, str(settings.log_level).upper(), logging.INFO)
    root = logging.getLogger()
    root.setLevel(level)

    if _configured:
        return

    formatter = logging.Formatter(_FORMAT, datefmt=_DATE_FORMAT)
    request_filter = RequestIdFilter()

    console = logging.StreamHandler(stream=sys.stderr)
    console.setFormatter(formatter)
    console.addFilter(request_filter)
    root.addHandler(console)

    if settings.log_file is not None and not _under_test(settings):
        path = Path(settings.log_file)
        path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            path,
            maxBytes=int(settings.log_max_bytes),
            backupCount=int(settings.log_backup_count),
            encoding="utf-8",
        )
        file_handler.setFormatter(formatter)
        file_handler.addFilter(request_filter)
        root.addHandler(file_handler)

    # httpx 每个请求一条 INFO，太吵；只看它的警告。
    logging.getLogger("httpx").setLevel(logging.WARNING)
    _configured = True


def _under_test(settings: Settings) -> bool:
    """测试时不写日志文件。

    只看 settings.env 不够：pytest 收集阶段可能已经用 .env 里的 dev 配置
    把 settings 缓存住了，所以再加一道 PYTEST_CURRENT_TEST 判断。
    """
    return settings.env == "test" or bool(os.environ.get("PYTEST_CURRENT_TEST"))


def reset_logging() -> None:
    """测试用：清掉已配置的 handler，允许换一套配置重新初始化。"""
    global _configured
    root = logging.getLogger()
    for handler in list(root.handlers):
        root.removeHandler(handler)
        handler.close()
    _configured = False
