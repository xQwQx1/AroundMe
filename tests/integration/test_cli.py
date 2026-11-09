from __future__ import annotations

import pytest

from app.cli import main
from app.config import get_settings


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_init_db_creates_database(tmp_path, monkeypatch) -> None:
    db_path = tmp_path / "cli.db"
    monkeypatch.setenv("AROUNDME_DATABASE_PATH", str(db_path))

    assert main(["init-db"]) == 0
    assert db_path.exists()


def test_init_db_is_idempotent(tmp_path, monkeypatch) -> None:
    db_path = tmp_path / "cli.db"
    monkeypatch.setenv("AROUNDME_DATABASE_PATH", str(db_path))

    assert main(["init-db"]) == 0
    assert main(["init-db"]) == 0
