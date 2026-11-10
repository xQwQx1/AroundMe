"""全局配置。

所有模块都从这里读取配置，避免把城市、路径、开关写死在各自的代码里。
密钥只从环境变量读取，不写进代码或仓库。
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class CityProfile:
    """一个城市的静态参数。换城市时新增一个实例，不改业务代码。"""

    code: str
    name: str
    center_lat: float
    center_lng: float
    bbox: tuple[float, float, float, float]  # (min_lat, min_lng, max_lat, max_lng)
    districts: tuple[str, ...]
    default_radius_km: float = 5.0
    timezone: str = "Asia/Shanghai"
    coord_system: str = "WGS84"
    language: str = "zh-CN"

    def contains(self, lat: float, lng: float) -> bool:
        """判断坐标是否落在城市外接矩形内（粗筛，不是精确行政边界）。"""
        min_lat, min_lng, max_lat, max_lng = self.bbox
        return min_lat <= lat <= max_lat and min_lng <= lng <= max_lng


GUANGZHOU = CityProfile(
    code="GZ",
    name="广州",
    center_lat=23.1291,
    center_lng=113.2644,
    bbox=(22.55, 112.95, 23.95, 114.05),
    districts=(
        "荔湾区",
        "越秀区",
        "海珠区",
        "天河区",
        "白云区",
        "黄埔区",
        "番禺区",
        "花都区",
        "南沙区",
        "从化区",
        "增城区",
    ),
)

# 目前只支持广州；以后加城市只要往这里加实例。
CITY_PROFILES: dict[str, CityProfile] = {GUANGZHOU.code: GUANGZHOU}


class Settings(BaseSettings):
    """运行期配置。环境变量前缀 AROUNDME_，也可以写在 .env 文件里。"""

    model_config = SettingsConfigDict(
        env_prefix="AROUNDME_",
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "AroundMe"
    app_version: str = "0.1.0"
    env: Literal["dev", "test", "prod"] = "dev"
    city_code: str = GUANGZHOU.code
    database_path: Path = PROJECT_ROOT / "data" / "aroundme.db"
    api_base_url: str = "http://127.0.0.1:8000"
    log_level: str = "INFO"

    # P0/P1 先关着，等对应阶段再打开。
    enable_llm: bool = False
    enable_agent: bool = False

    # DeepSeek 走 OpenAI 兼容协议；密钥只从环境变量来。
    llm_base_url: str = "https://api.deepseek.com/v1"
    llm_model: str = "deepseek-chat"
    llm_api_key: str | None = None
    llm_timeout_seconds: float = 30.0

    @field_validator("city_code")
    @classmethod
    def _normalize_city_code(cls, value: str) -> str:
        code = value.strip().upper()
        if code not in CITY_PROFILES:
            known = "、".join(sorted(CITY_PROFILES))
            raise ValueError(f"未知城市代码 {value!r}，目前支持：{known}")
        return code

    @field_validator("database_path")
    @classmethod
    def _resolve_database_path(cls, value: Path) -> Path:
        return value if value.is_absolute() else PROJECT_ROOT / value

    @field_validator("llm_api_key")
    @classmethod
    def _blank_key_to_none(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None

    @property
    def city(self) -> CityProfile:
        return CITY_PROFILES[self.city_code]


@lru_cache
def get_settings() -> Settings:
    """进程内只创建一次；测试里直接实例化 Settings()，避免缓存干扰。"""
    return Settings()
