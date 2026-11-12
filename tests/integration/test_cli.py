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
    # 主种子 30 条 + 补充来源 5 条新的；另外 3 条重复被合并。
    assert count == 35


def test_search_prints_ranked_results(tmp_path, monkeypatch, capsys) -> None:
    db_path = tmp_path / "cli-search.db"
    monkeypatch.setenv("AROUNDME_DATABASE_PATH", str(db_path))
    assert main(["seed"]) == 0

    assert main(["search", "--radius", "50", "--limit", "3"]) == 0

    output = capsys.readouterr().out
    assert "候选 35 条" in output
    assert "得分" in output


def test_trust_recomputes_scores(tmp_path, monkeypatch, capsys) -> None:
    db_path = tmp_path / "cli-trust.db"
    monkeypatch.setenv("AROUNDME_DATABASE_PATH", str(db_path))
    assert main(["seed"]) == 0

    assert main(["trust"]) == 0

    output = capsys.readouterr().out
    assert "重算可信度" in output
    assert "A 可信" in output


def test_search_reports_missing_database(tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("AROUNDME_DATABASE_PATH", str(tmp_path / "missing.db"))

    assert main(["search"]) == 1

    output = capsys.readouterr().out
    assert "init-db" in output


def test_search_rejects_invalid_radius(tmp_path, monkeypatch, capsys) -> None:
    db_path = tmp_path / "cli-search.db"
    monkeypatch.setenv("AROUNDME_DATABASE_PATH", str(db_path))
    assert main(["init-db"]) == 0

    assert main(["search", "--radius", "0"]) == 2

    assert "radius_km" in capsys.readouterr().out
