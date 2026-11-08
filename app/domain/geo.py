"""地理坐标与距离计算。

约定：
- 纬度 lat 表示南北，经度 lng 表示东西。
- 全项目统一使用 WGS-84 坐标；GCJ-02 在数据源适配器边界转换。
"""

from __future__ import annotations

from dataclasses import dataclass
from math import asin, cos, radians, sin, sqrt

from app.domain.errors import DomainValidationError

EARTH_RADIUS_KM = 6371.0088


@dataclass(frozen=True)
class GeoPoint:
    """一个地理坐标点。构造时校验范围，非法坐标无法进入领域层。"""

    lat: float
    lng: float

    def __post_init__(self) -> None:
        if not -90 <= self.lat <= 90:
            raise DomainValidationError("lat", "纬度必须在 -90 到 90 之间")
        if not -180 <= self.lng <= 180:
            raise DomainValidationError("lng", "经度必须在 -180 到 180 之间")


def haversine_km(a: GeoPoint, b: GeoPoint) -> float:
    """用 Haversine 公式计算两点球面距离，单位公里。"""
    lat1, lng1 = radians(a.lat), radians(a.lng)
    lat2, lng2 = radians(b.lat), radians(b.lng)

    dlat = lat2 - lat1
    dlng = lng2 - lng1
    h = sin(dlat / 2) ** 2 + cos(lat1) * cos(lat2) * sin(dlng / 2) ** 2

    # 浮点误差可能让 h 略大于 1，夹一下避免 asin 定义域错误。
    h = min(1.0, max(0.0, h))
    return 2 * EARTH_RADIUS_KM * asin(sqrt(h))


def within_radius(center: GeoPoint, point: GeoPoint, radius_km: float) -> bool:
    """判断 point 是否在 center 的 radius_km 范围内（包含边界）。"""
    if radius_km <= 0:
        raise DomainValidationError("radius_km", "半径必须大于 0")
    return haversine_km(center, point) <= radius_km
