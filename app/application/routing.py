"""路线规划应用服务：文本/坐标 → 一条可执行的路线。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from app.application.errors import RouteError, RouteUnavailableError
from app.application.geocoding import Geocoder, geocode_text
from app.config import CityProfile
from app.domain.geo import GeoPoint
from app.infra.routing import RouteStep, TencentRouteClient

MODE_LABELS = {
    "walking": "步行",
    "bicycling": "骑行",
    "driving": "驾车",
}


@dataclass(frozen=True)
class RoutePlan:
    mode: str
    distance_km: float
    duration_min: float
    origin: GeoPoint
    destination: GeoPoint
    origin_label: str
    destination_label: str
    steps: tuple[RouteStep, ...]


def plan_route(
    db_path: Path | str,
    city: CityProfile,
    *,
    client: TencentRouteClient | None,
    origin: GeoPoint | None = None,
    origin_text: str | None = None,
    destination: GeoPoint | None = None,
    destination_text: str | None = None,
    mode: str = "walking",
    geocoder: Geocoder | None = None,
) -> RoutePlan:
    if client is None:
        raise RouteUnavailableError(
            "没有配置腾讯地图 key，无法规划路线。请设置 AROUNDME_TENCENT_MAP_KEY。"
        )

    start, start_label = _resolve(
        db_path, city, origin, origin_text, geocoder, "起点"
    )
    end, end_label = _resolve(
        db_path, city, destination, destination_text, geocoder, "终点"
    )

    result = client.route(start, end, mode=mode)
    if result.distance_km <= 0:
        raise RouteError("路线长度为 0：起终点可能太近，换一个目的地再试。")

    return RoutePlan(
        mode=result.mode,
        distance_km=result.distance_km,
        duration_min=result.duration_min,
        origin=start,
        destination=end,
        origin_label=start_label,
        destination_label=end_label,
        steps=result.steps,
    )


def _resolve(
    db_path: Path | str,
    city: CityProfile,
    point: GeoPoint | None,
    text: str | None,
    geocoder: Geocoder | None,
    label: str,
) -> tuple[GeoPoint, str]:
    if point is not None:
        return point, f"{point.lat:.5f},{point.lng:.5f}"
    if not text:
        raise RouteError(f"{label}不能为空：给一个地点名或坐标。")

    located = geocode_text(db_path, city, text, geocoder=geocoder)
    return located.point, located.formatted_address or located.query
