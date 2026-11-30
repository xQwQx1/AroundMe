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


def test_ingest_imports_all_registered_sources(
    tmp_path, monkeypatch, capsys
) -> None:
    db_path = tmp_path / "cli-ingest.db"
    monkeypatch.setenv("AROUNDME_DATABASE_PATH", str(db_path))

    assert main(["ingest"]) == 0

    with closing(connect(db_path)) as conn:
        count = conn.execute("SELECT COUNT(*) AS n FROM event").fetchone()["n"]

    # 主种子 30 + 补充来源新增 5 + JSON 来源新增 4。
    assert count == 39
    assert "合计新增" in capsys.readouterr().out


def test_sources_command_reports_health(tmp_path, monkeypatch, capsys) -> None:
    db_path = tmp_path / "cli-sources.db"
    monkeypatch.setenv("AROUNDME_DATABASE_PATH", str(db_path))
    assert main(["ingest"]) == 0

    assert main(["sources"]) == 0

    output = capsys.readouterr().out
    assert "seed-gz" in output
    assert "json-gz" in output
    assert "正常" in output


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


def test_locate_without_map_key_reports_actionable_error(
    tmp_path, monkeypatch, capsys
) -> None:
    db_path = tmp_path / "cli-locate.db"
    monkeypatch.setenv("AROUNDME_DATABASE_PATH", str(db_path))
    assert main(["init-db"]) == 0

    assert main(["locate", "--text", "珠江新城"]) == 1

    output = capsys.readouterr().out
    assert "AROUNDME_TENCENT_MAP_KEY" in output


def test_search_by_place_without_map_key_fails_cleanly(
    tmp_path, monkeypatch, capsys
) -> None:
    db_path = tmp_path / "cli-place.db"
    monkeypatch.setenv("AROUNDME_DATABASE_PATH", str(db_path))
    assert main(["init-db"]) == 0

    assert main(["search", "--place", "珠江新城"]) == 1

    output = capsys.readouterr().out
    assert "地点解析失败" in output


def test_place_and_coordinates_are_mutually_exclusive(
    tmp_path, monkeypatch, capsys
) -> None:
    db_path = tmp_path / "cli-conflict.db"
    monkeypatch.setenv("AROUNDME_DATABASE_PATH", str(db_path))
    assert main(["init-db"]) == 0

    assert main(["search", "--place", "珠江新城", "--lat", "23.1"]) == 2

    assert "只能二选一" in capsys.readouterr().out
