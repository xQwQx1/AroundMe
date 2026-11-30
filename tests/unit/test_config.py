from __future__ import annotations

import os

import pytest
from pydantic import ValidationError

from app.config import CITY_PROFILES, GUANGZHOU, PROJECT_ROOT, Settings


@pytest.fixture(autouse=True)
def _clean_aroundme_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """每个测试开始前清掉 AROUNDME_ 开头的环境变量，避免互相污染。"""
    for key in list(os.environ):
        if key.startswith("AROUNDME_"):
            monkeypatch.delenv(key, raising=False)


def load_settings(**overrides) -> Settings:
    """测试不读 .env 文件，只读显式参数和当前环境变量。"""
    return Settings(_env_file=None, **overrides)


def test_default_city_is_guangzhou() -> None:
    settings = load_settings()
    assert settings.city_code == "GZ"
    assert settings.city.name == "广州"
    assert settings.city.default_radius_km == 5.0


def test_guangzhou_center_is_inside_bbox() -> None:
    assert GUANGZHOU.contains(GUANGZHOU.center_lat, GUANGZHOU.center_lng)


def test_guangzhou_has_eleven_districts() -> None:
    assert len(GUANGZHOU.districts) == 11
    assert "天河区" in GUANGZHOU.districts
    assert "越秀区" in GUANGZHOU.districts


def test_outside_point_is_not_contained() -> None:
    # 北京天安门，显然不在广州
    assert not GUANGZHOU.contains(39.9087, 116.3975)


def test_unknown_city_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AROUNDME_CITY_CODE", "XX")
    with pytest.raises(ValidationError):
        load_settings()


def test_city_code_is_normalized(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AROUNDME_CITY_CODE", " gz ")
    assert load_settings().city_code == "GZ"


def test_default_database_path_is_under_project_root() -> None:
    assert load_settings().database_path == PROJECT_ROOT / "data" / "aroundme.db"


def test_database_path_can_be_overridden(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    db = tmp_path / "custom.db"
    monkeypatch.setenv("AROUNDME_DATABASE_PATH", str(db))
    assert load_settings().database_path == db


def test_relative_database_path_resolves_to_project_root(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AROUNDME_DATABASE_PATH", "data/other.db")
    assert load_settings().database_path == PROJECT_ROOT / "data" / "other.db"


def test_llm_and_agent_are_off_by_default() -> None:
    settings = load_settings()
    assert settings.enable_llm is False
    assert settings.enable_agent is False


def test_blank_api_key_becomes_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AROUNDME_LLM_API_KEY", "   ")
    assert load_settings().llm_api_key is None


def test_api_base_url_has_default() -> None:
    assert load_settings().api_base_url == "http://127.0.0.1:8000"


def test_api_base_url_can_be_overridden(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AROUNDME_API_BASE_URL", "http://127.0.0.1:9000")
    assert load_settings().api_base_url == "http://127.0.0.1:9000"


def test_registry_contains_guangzhou() -> None:
    assert CITY_PROFILES["GZ"] is GUANGZHOU


def test_agent_budget_defaults() -> None:
    settings = load_settings()
    assert settings.agent_max_steps == 6
    assert settings.agent_max_seconds == 20.0
    assert settings.agent_max_tokens == 20_000


def test_agent_budget_can_be_overridden(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AROUNDME_AGENT_MAX_STEPS", "3")
    monkeypatch.setenv("AROUNDME_AGENT_MAX_SECONDS", "120")
    monkeypatch.setenv("AROUNDME_AGENT_MAX_TOKENS", "8000")

    settings = load_settings()
    assert settings.agent_max_steps == 3
    assert settings.agent_max_seconds == 120.0
    assert settings.agent_max_tokens == 8_000


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("AROUNDME_AGENT_MAX_STEPS", "0"),
        ("AROUNDME_AGENT_MAX_STEPS", "99"),
        ("AROUNDME_AGENT_MAX_SECONDS", "0"),
        ("AROUNDME_AGENT_MAX_TOKENS", "10"),
        ("AROUNDME_GEOCODE_TIMEOUT_SECONDS", "0"),
    ],
)
def test_invalid_limits_are_rejected(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError):
        load_settings()


def test_blank_tencent_key_becomes_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AROUNDME_TENCENT_MAP_KEY", "   ")
    assert load_settings().tencent_map_key is None


def test_tencent_key_and_zhipu_endpoint_can_be_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AROUNDME_TENCENT_MAP_KEY", "abc-key")
    monkeypatch.setenv(
        "AROUNDME_LLM_BASE_URL", "https://open.bigmodel.cn/api/paas/v4"
    )
    monkeypatch.setenv("AROUNDME_LLM_MODEL", "glm-4.7-flash")

    settings = load_settings()
    assert settings.tencent_map_key == "abc-key"
    assert settings.llm_base_url == "https://open.bigmodel.cn/api/paas/v4"
    assert settings.llm_model == "glm-4.7-flash"
