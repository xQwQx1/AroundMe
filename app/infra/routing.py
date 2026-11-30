"""腾讯位置服务「路线规划」适配器。

三种方式：walking（步行）、bicycling（骑行）、driving（驾车）。
接口要求 GCJ-02 坐标，所以起终点先转成 GCJ，再把结果的距离/时长往外传。

用途：用户说“散步/骑车过去怎么走”“从 A 到 B 多远”时，给一条真实路线，
而不是让模型编一个“大概 20 分钟”。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

from app.application.errors import RouteError
from app.config import Settings
from app.domain.geo import GeoPoint, wgs84_to_gcj02

TENCENT_DIRECTION_URL = "https://apis.map.qq.com/ws/direction/v1"
VALID_MODES = ("walking", "bicycling", "driving")

_KEY_HINTS: dict[int, str] = {
    110: "服务端调用被「域名白名单」拦了：把控制台 Key 的域名白名单留空。",
    112: "「授权IP」不匹配：请留空，或加入本机公网 IP。",
    120: "请求太频繁，稍等再试。",
    121: "该 Key 今日额度已用完：到控制台「配额管理」分配路线规划额度。",
    122: "该 Key 本月额度已用完：到控制台「配额管理」查看。",
    190: "请求来源未被授权，请检查 Key 的配额分配。",
    347: "起终点太近或参数不合法，换两个点再试。",
    348: "参数错误：检查起终点坐标是否为「纬度,经度」。",
}


@dataclass(frozen=True)
class RouteStep:
    instruction: str
    distance_m: int
    duration_s: int


@dataclass(frozen=True)
class RouteResult:
    mode: str
    distance_km: float
    duration_min: float
    steps: tuple[RouteStep, ...]
    polyline: str | None = None


@dataclass(frozen=True)
class TencentRouteClient:
    key: str
    base_url: str = TENCENT_DIRECTION_URL
    timeout: float = 8.0
    client: httpx.Client | None = None

    def __post_init__(self) -> None:
        if not self.key.strip():
            raise ValueError("腾讯地图 key 不能为空")

    def route(
        self,
        origin: GeoPoint,
        destination: GeoPoint,
        *,
        mode: str = "walking",
    ) -> RouteResult:
        if mode not in VALID_MODES:
            raise RouteError(f"不支持的出行方式：{mode}")

        start = wgs84_to_gcj02(origin)
        end = wgs84_to_gcj02(destination)
        params: dict[str, Any] = {
            "from": f"{start.lat},{start.lng}",
            "to": f"{end.lat},{end.lng}",
            "key": self.key,
            "output": "json",
        }

        payload = self._request(mode, params)
        status = payload.get("status")
        if status != 0:
            message = str(payload.get("message") or "未知错误")
            hint = _KEY_HINTS.get(status) if isinstance(status, int) else None
            raise RouteError(
                f"路线规划失败（{status}）：{message}"
                + (f"。{hint}" if hint else "")
            )

        result = payload.get("result")
        routes = result.get("routes") if isinstance(result, dict) else None
        if not isinstance(routes, list) or not routes:
            raise RouteError("路线规划没有返回可用路线")

        route = routes[0]
        steps = tuple(
            RouteStep(
                instruction=str(item.get("instruction") or ""),
                distance_m=int(item.get("distance") or 0),
                duration_s=int(item.get("duration") or 0),
            )
            for item in route.get("steps") or []
            if isinstance(item, dict)
        )

        return RouteResult(
            mode=mode,
            distance_km=round(float(route.get("distance") or 0) / 1000, 2),
            duration_min=round(float(route.get("duration") or 0) / 60, 1),
            steps=steps,
            polyline=route.get("polyline"),
        )

    def _request(self, mode: str, params: dict[str, Any]) -> dict[str, Any]:
        url = f"{self.base_url.rstrip('/')}/{mode}/"
        try:
            if self.client is not None:
                response = self.client.get(url, params=params)
            else:
                with httpx.Client(timeout=self.timeout) as owned:
                    response = owned.get(url, params=params)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise RouteError(f"请求路线规划失败：{exc}") from exc

        try:
            payload = response.json()
        except ValueError as exc:
            raise RouteError("路线规划返回的不是 JSON") from exc
        if not isinstance(payload, dict):
            raise RouteError("路线规划返回格式不对")
        return payload


def route_client_from_settings(settings: Settings) -> TencentRouteClient | None:
    if settings.tencent_map_key is None:
        return None
    return TencentRouteClient(
        settings.tencent_map_key,
        base_url=settings.route_base_url,
        timeout=settings.geocode_timeout_seconds,
    )
