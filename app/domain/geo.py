"""地理坐标与距离计算。

约定：
- 纬度 lat 表示南北，经度 lng 表示东西。
- 全项目统一使用 WGS-84 坐标；GCJ-02 在数据源适配器边界转换。
"""

from __future__ import annotations

from dataclasses import dataclass
from math import asin, cos, pi, radians, sin, sqrt

from app.domain.errors import DomainValidationError

EARTH_RADIUS_KM = 6371.0088

# GCJ-02 偏移算法用的椭球参数（克拉索夫斯基椭球）。
_GCJ_A = 6378245.0
_GCJ_EE = 0.00669342162296594323
# 粗略的国境范围：范围外不做偏移，避免把海外坐标算歪。
_CHINA_LNG = (73.66, 135.05)
_CHINA_LAT = (3.86, 53.55)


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


def wgs84_to_gcj02(point: GeoPoint) -> GeoPoint:
    """WGS-84 → GCJ-02（国内地图服务使用的火星坐标）。

    国境范围外原样返回：偏移算法只在中国境内有意义。
    """
    if _outside_china(point):
        return point

    dlat = _transform_lat(point.lng - 105.0, point.lat - 35.0)
    dlng = _transform_lng(point.lng - 105.0, point.lat - 35.0)

    rad_lat = radians(point.lat)
    magic = 1 - _GCJ_EE * sin(rad_lat) ** 2
    sqrt_magic = sqrt(magic)

    dlat = (dlat * 180.0) / ((_GCJ_A * (1 - _GCJ_EE)) / (magic * sqrt_magic) * pi)
    dlng = (dlng * 180.0) / (_GCJ_A / sqrt_magic * cos(rad_lat) * pi)

    return GeoPoint(point.lat + dlat, point.lng + dlng)


def gcj02_to_wgs84(point: GeoPoint) -> GeoPoint:
    """GCJ-02 → WGS-84。

    正向公式没有解析反函数，这里用不动点迭代反解，
    迭代 10 次后误差在 1e-7 度量级（约 1 厘米），远超业务需要。
    """
    if _outside_china(point):
        return point

    guess = GeoPoint(point.lat, point.lng)
    for _ in range(10):
        projected = wgs84_to_gcj02(guess)
        dlat = projected.lat - point.lat
        dlng = projected.lng - point.lng
        if abs(dlat) < 1e-9 and abs(dlng) < 1e-9:
            break
        guess = GeoPoint(guess.lat - dlat, guess.lng - dlng)

    return guess


def _outside_china(point: GeoPoint) -> bool:
    return not (
        _CHINA_LNG[0] < point.lng < _CHINA_LNG[1]
        and _CHINA_LAT[0] < point.lat < _CHINA_LAT[1]
    )


def _transform_lat(x: float, y: float) -> float:
    ret = (
        -100.0
        + 2.0 * x
        + 3.0 * y
        + 0.2 * y * y
        + 0.1 * x * y
        + 0.2 * sqrt(abs(x))
    )
    ret += (20.0 * sin(6.0 * x * pi) + 20.0 * sin(2.0 * x * pi)) * 2.0 / 3.0
    ret += (20.0 * sin(y * pi) + 40.0 * sin(y / 3.0 * pi)) * 2.0 / 3.0
    ret += (160.0 * sin(y / 12.0 * pi) + 320.0 * sin(y * pi / 30.0)) * 2.0 / 3.0
    return ret


def _transform_lng(x: float, y: float) -> float:
    ret = (
        300.0
        + x
        + 2.0 * y
        + 0.1 * x * x
        + 0.1 * x * y
        + 0.1 * sqrt(abs(x))
    )
    ret += (20.0 * sin(6.0 * x * pi) + 20.0 * sin(2.0 * x * pi)) * 2.0 / 3.0
    ret += (20.0 * sin(x * pi) + 40.0 * sin(x / 3.0 * pi)) * 2.0 / 3.0
    ret += (150.0 * sin(x / 12.0 * pi) + 300.0 * sin(x / 30.0 * pi)) * 2.0 / 3.0
    return ret
