from __future__ import annotations

from contextlib import closing

import pytest

from app.cli import main
from app.config import get_settings
from app.infra.db.connection import connect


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


def test_seed_imports_data(tmp_path, monkeypatch) -> None:
    db_path = tmp_path / "cli-seed.db"
    monkeypatch.setenv("AROUNDME_DATABASE_PATH", str(db_path))

    assert main(["seed"]) == 0

    with closing(connect(db_path)) as conn:
        count = conn.execute("SELECT COUNT(*) AS n FROM event").fetchone()["n"]
    assert count == 30
