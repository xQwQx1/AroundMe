from __future__ import annotations

import logging
from pathlib import Path

import pytest

from app.config import Settings
from app.logging import (
    RequestIdFilter,
    configure_logging,
    get_request_id,
    new_request_id,
    reset_logging,
    reset_request_id,
    set_request_id,
)


@pytest.fixture(autouse=True)
def _clean_logging():
    reset_logging()
    yield
    reset_logging()


def test_request_id_filter_injects_current_id() -> None:
    record = logging.LogRecord("x", logging.INFO, __file__, 1, "hi", None, None)
    token = set_request_id("req123")
    try:
        assert RequestIdFilter().filter(record) is True
        assert record.request_id == "req123"  # type: ignore[attr-defined]
        assert get_request_id() == "req123"
    finally:
        reset_request_id(token)
    assert get_request_id() == "-"


def test_new_request_id_is_short_hex() -> None:
    rid = new_request_id()
    assert len(rid) == 8
    assert all(char in "0123456789abcdef" for char in rid)


def test_console_log_contains_request_id(capsys) -> None:
    settings = Settings(_env_file=None, log_file=None, log_level="INFO")
    configure_logging(settings)

    token = set_request_id("abcd1234")
    logging.getLogger("app.test").info("hello world")
    reset_request_id(token)

    err = capsys.readouterr().err
    assert "hello world" in err
    assert "abcd1234" in err
    assert "app.test" in err


def test_configure_logging_is_idempotent() -> None:
    settings = Settings(_env_file=None, log_file=None)
    configure_logging(settings)
    before = len(logging.getLogger().handlers)

    configure_logging(settings)

    # pytest 自己也会挂 handler，所以比较“调用前后有没有增加”，而不是绝对数量。
    assert len(logging.getLogger().handlers) == before


def test_file_handler_is_bounded_by_rotation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 这个用例要真的写文件，所以临时去掉“测试时不写文件”的开关。
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    log_path = tmp_path / "aroundme.log"
    settings = Settings(
        _env_file=None,
        env="dev",
        log_file=log_path,
        log_max_bytes=10_000,
        log_backup_count=1,
        log_level="INFO",
    )
    configure_logging(settings)

    logger = logging.getLogger("app.test")
    for _ in range(200):
        logger.info("x" * 200)

    files = list(tmp_path.glob("aroundme.log*"))
    assert files
    total = sum(path.stat().st_size for path in files)
    # 单文件 10KB + 1 个备份，允许一点余量
    assert total <= 10_000 * 2 + 5_000


def test_test_env_does_not_write_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    log_path = tmp_path / "test.log"
    settings = Settings(_env_file=None, env="test", log_file=log_path)
    configure_logging(settings)

    logging.getLogger("app.test").info("hello")

    assert not log_path.exists()


def test_invalid_log_level_is_rejected() -> None:
    with pytest.raises(ValueError):
        Settings(_env_file=None, log_level="LOUD")
