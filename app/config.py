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


# 区级中心点（WGS-84，粗到“区中心”就够用）。
# 用户不定位、也不想手填坐标时，选一个区就能按那个区搜，而不是永远从越秀出发。
DISTRICT_CENTERS: dict[str, tuple[float, float]] = {
    "荔湾区": (23.1252, 113.2442),
    "越秀区": (23.1291, 113.2668),
    "海珠区": (23.0980, 113.3170),
    "天河区": (23.1240, 113.3610),
    "白云区": (23.1570, 113.2730),
    "黄埔区": (23.1060, 113.4590),
    "番禺区": (22.9380, 113.3840),
    "花都区": (23.4040, 113.2200),
    "南沙区": (22.8010, 113.5250),
    "从化区": (23.5490, 113.5860),
    "增城区": (23.2610, 113.8100),
}


def district_center(name: str) -> tuple[float, float] | None:
    return DISTRICT_CENTERS.get(name)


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
    # 浏览器里打开的页面地址。定位页取到坐标后要跳回这里，
    # 所以它必须和用户实际访问的地址一致（用 start.bat 时就是默认值）。
    ui_url: str = "http://127.0.0.1:8501/"
    log_level: str = "INFO"
    # 日志文件按大小轮转：磁盘占用上限 ≈ log_max_bytes × (log_backup_count + 1)。
    # 设成空字符串可以关掉文件日志（只打控制台）。
    log_file: Path | None = PROJECT_ROOT / "logs" / "aroundme.log"
    log_max_bytes: int = 5_000_000
    log_backup_count: int = 5

    # P0/P1 先关着，等对应阶段再打开。
    enable_llm: bool = False
    enable_agent: bool = False

    # 是否启用需要联网的实时数据源（如广州图书馆、秀动、省文旅厅审批）。
    # 测试/离线环境设为 false，ingest 只跑本地源。
    enable_live_sources: bool = True

    # 是否导入合成演示数据（seed-gz / manual-gz / json-gz）。
    # 真实数据接上后默认关闭，避免搜索结果里混进“测试活动”。
    enable_demo_sources: bool = False

    # 广州图书馆列表页翻页数。列表共 1700+ 页，抓太多既慢也没必要。
    library_max_pages: int = 12

    # 抓取后给“有场馆但没坐标”的活动补地理编码。
    # 每次最多补这么多条，避免一次性耗光地图配额。
    enable_geo_enrichment: bool = True
    geo_enrichment_limit: int = 60

    # DeepSeek 走 OpenAI 兼容协议；密钥只从环境变量来。
    llm_base_url: str = "https://api.deepseek.com/v1"
    llm_model: str = "deepseek-chat"
    llm_api_key: str | None = None
    llm_timeout_seconds: float = 30.0

    # 腾讯位置服务：只用来把“地点”文本转成坐标；没配 key 时该功能关闭。
    tencent_map_key: str | None = None
    geocode_base_url: str = "https://apis.map.qq.com/ws/geocoder/v1/"
    geocode_timeout_seconds: float = 5.0

    # 腾讯地点搜索：按关键词找“附近有哪些公园/动物园/电影院”。
    place_search_base_url: str = "https://apis.map.qq.com/ws/place/v1/search"
    place_timeout_seconds: float = 8.0
    # 腾讯路线规划：步行 / 骑行 / 驾车
    route_base_url: str = "https://apis.map.qq.com/ws/direction/v1"

    # 地图底图：gaode 有中文建筑/POI，osm 是国际通用底图。
    # 公司/生产环境请换成有授权的底图（腾讯/高德 JS API），见 docs/local-run.md。
    map_tiles: Literal["gaode", "osm"] = "gaode"

    # Tavily 联网检索：没配 key 时“联网线索”功能整体关闭。
    tavily_api_key: str | None = None
    tavily_base_url: str = "https://api.tavily.com"
    tavily_timeout_seconds: float = 20.0
    web_search_daily_limit: int = 30
    web_search_max_results: int = 5

    # Agent 预算。本地小模型慢，允许按机器性能放大。
    agent_max_steps: int = 6
    agent_max_seconds: float = 20.0
    agent_max_tokens: int = 20_000
    # 结果不够时最多重规划几次（每次多花一轮工具调用 + 一次评审请求）。
    # 默认 1：也就是“最多两轮”——实测空区域再重试也一样是 0 条，多试只是白花额度。
    # 0 = 关闭 critic，回到“查一次就回答”。
    agent_max_replans: int = 1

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

    @field_validator("llm_api_key", "tencent_map_key", "tavily_api_key")
    @classmethod
    def _blank_key_to_none(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None

    @field_validator("agent_max_steps")
    @classmethod
    def _check_max_steps(cls, value: int) -> int:
        if not 1 <= value <= 20:
            raise ValueError("Agent 最大步数必须在 1 到 20 之间")
        return value

    @field_validator("agent_max_seconds")
    @classmethod
    def _check_max_seconds(cls, value: float) -> float:
        if not 1 <= value <= 300:
            raise ValueError("Agent 超时必须在 1 到 300 秒之间")
        return value

    @field_validator("agent_max_tokens")
    @classmethod
    def _check_max_tokens(cls, value: int) -> int:
        if not 1_000 <= value <= 200_000:
            raise ValueError("Agent token 预算必须在 1000 到 200000 之间")
        return value

    @field_validator("agent_max_replans")
    @classmethod
    def _check_max_replans(cls, value: int) -> int:
        if not 0 <= value <= 5:
            raise ValueError("Agent 重规划次数必须在 0 到 5 之间")
        return value

    @field_validator("geocode_timeout_seconds")
    @classmethod
    def _check_geocode_timeout(cls, value: float) -> float:
        if not 1 <= value <= 30:
            raise ValueError("地理编码超时必须在 1 到 30 秒之间")
        return value

    @field_validator("library_max_pages")
    @classmethod
    def _check_library_pages(cls, value: int) -> int:
        if not 1 <= value <= 60:
            raise ValueError("图书馆翻页数必须在 1 到 60 之间")
        return value

    @field_validator("geo_enrichment_limit")
    @classmethod
    def _check_enrichment_limit(cls, value: int) -> int:
        if not 1 <= value <= 500:
            raise ValueError("补坐标条数必须在 1 到 500 之间")
        return value

    @field_validator("log_file", mode="before")
    @classmethod
    def _blank_log_file_to_none(cls, value: object) -> object:
        if isinstance(value, str):
            value = value.strip()
            return value or None
        return value

    @field_validator("log_level")
    @classmethod
    def _check_log_level(cls, value: str) -> str:
        level = value.strip().upper()
        allowed = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        if level not in allowed:
            raise ValueError(f"日志级别必须是 {'/'.join(sorted(allowed))}")
        return level

    @field_validator("log_max_bytes")
    @classmethod
    def _check_log_max_bytes(cls, value: int) -> int:
        if not 10_000 <= value <= 100_000_000:
            raise ValueError("单个日志文件大小必须在 10KB 到 100MB 之间")
        return value

    @field_validator("log_backup_count")
    @classmethod
    def _check_log_backup_count(cls, value: int) -> int:
        if not 0 <= value <= 50:
            raise ValueError("日志备份个数必须在 0 到 50 之间")
        return value

    @property
    def city(self) -> CityProfile:
        return CITY_PROFILES[self.city_code]


@lru_cache
def get_settings() -> Settings:
    """进程内只创建一次；测试里直接实例化 Settings()，避免缓存干扰。"""
    return Settings()
