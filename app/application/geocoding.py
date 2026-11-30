"""地理编码应用服务。

职责：
1. 把用户输入的“地点”归一化（去多余空白、限长）；
2. 先查缓存，命中就不打地图服务；
3. 调地图提供方（腾讯），把结果收敛到目标城市内；
4. 成功结果写回缓存。

地图提供方通过 `Geocoder` 协议注入：应用层不 import httpx，
测试里可以传一个假实现，不需要网络。
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Protocol

from app.application.errors import (
    GeocodingError,
    GeocodingUnavailableError,
    LocationNotFoundError,
)
from app.config import CityProfile
from app.domain.errors import DomainValidationError
from app.domain.geo import GeoPoint
from app.infra.db.connection import connect
from app.infra.db.repositories.geocode_repo import GeocodeCacheRepository

MAX_QUERY_LENGTH = 120
# 地址会变（店搬了、路改名了），缓存不能永久有效。
MAX_CACHE_AGE = timedelta(days=180)


@dataclass(frozen=True)
class GeocodeHit:
    """地图提供方返回的一条结果，坐标已经转成 WGS-84。"""

    point: GeoPoint
    formatted_address: str | None = None
    district: str | None = None
    city: str | None = None
    reliability: int | None = None
    level: int | None = None


class Geocoder(Protocol):
    """把地址文本解析成坐标。实现放在 infra 层。"""

    provider: str

    def geocode(self, text: str, *, city: str | None = None) -> GeocodeHit: ...


@dataclass(frozen=True)
class GeocodeResult:
    query: str
    point: GeoPoint
    formatted_address: str | None
    district: str | None
    source: str  # "cache" | "provider"
    provider: str | None = None


def geocode_text(
    db_path: Path | str,
    city: CityProfile,
    text: str,
    *,
    geocoder: Geocoder | None,
    now: datetime | None = None,
    use_cache: bool = True,
) -> GeocodeResult:
    """把地点文本解析成城市内的一个坐标。

    geocoder 为 None 表示没有配置地图服务，抛 GeocodingUnavailableError，
    调用方据此给出“去申请 key”的提示，而不是返回一个错误坐标。
    """
    normalized = normalize_location_text(text)
    moment = now or datetime.now(timezone.utc)

    cached = _read_cache(db_path, city.name, normalized) if use_cache else None
    if cached is not None and moment - cached.created_at <= MAX_CACHE_AGE:
        return GeocodeResult(
            query=normalized,
            point=cached.point,
            formatted_address=cached.formatted_address,
            district=cached.district,
            source="cache",
            provider=cached.provider,
        )

    if geocoder is None:
        raise GeocodingUnavailableError(
            "没有配置地图服务，无法识别地点。请设置 AROUNDME_TENCENT_MAP_KEY。"
        )

    hit = geocoder.geocode(normalized, city=city.name)
    if not city.contains(hit.point.lat, hit.point.lng):
        raise LocationNotFoundError(
            f"「{normalized}」解析到了{city.name}之外，请写得更具体一些。"
        )

    _write_cache(
        db_path,
        city.name,
        normalized,
        hit,
        provider=geocoder.provider,
    )

    return GeocodeResult(
        query=normalized,
        point=hit.point,
        formatted_address=hit.formatted_address,
        district=hit.district,
        source="provider",
        provider=geocoder.provider,
    )


def normalize_location_text(text: str) -> str:
    normalized = " ".join(text.split())
    if not normalized:
        raise DomainValidationError("text", "地点不能为空")
    if len(normalized) > MAX_QUERY_LENGTH:
        raise DomainValidationError(
            "text", f"地点最多 {MAX_QUERY_LENGTH} 个字符"
        )
    return normalized


def _read_cache(db_path: Path | str, city: str, query: str):
    """缓存只是加速手段：表不存在或读失败都当没命中，不影响主流程。"""
    path = Path(db_path)
    if not path.exists():
        return None

    try:
        conn = connect(path)
    except sqlite3.Error:
        return None

    try:
        return GeocodeCacheRepository(conn).get(query, city)
    except sqlite3.Error:
        return None
    finally:
        conn.close()


def _write_cache(
    db_path: Path | str,
    city: str,
    query: str,
    hit: GeocodeHit,
    *,
    provider: str,
) -> None:
    path = Path(db_path)
    if not path.exists():
        return

    try:
        conn = connect(path)
    except sqlite3.Error:
        return

    try:
        with conn:
            GeocodeCacheRepository(conn).put(
                query,
                city,
                hit.point,
                formatted_address=hit.formatted_address,
                district=hit.district,
                provider=provider,
            )
    except sqlite3.Error:
        # 缓存写失败不影响这次搜索的结果。
        pass
    finally:
        conn.close()
