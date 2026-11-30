"""腾讯位置服务「地点搜索」适配器。

用途：按关键词找附近的公园、动物园、电影院等场地。
接口：https://apis.map.qq.com/ws/place/v1/search

和地理编码适配器的约定一致：
1. 腾讯返回 GCJ-02，这里统一转成 WGS-84 再往外传；
2. 只负责“关键词 → 场地列表”，不做距离过滤，那是应用层的事；
3. Key 错误和额度错误要给出能直接照做的提示，而不是一句“请求失败”。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import httpx

from app.application.errors import VenueSearchError
from app.config import Settings
from app.domain.geo import GeoPoint, gcj02_to_wgs84, wgs84_to_gcj02

TENCENT_PLACE_URL = "https://apis.map.qq.com/ws/place/v1/search"
DEFAULT_CITY = "广州"

_KEY_ERROR_HINTS: dict[int, str] = {
    110: "服务端调用被「域名白名单」拦了：把控制台 Key 的域名白名单留空。",
    111: "Key 格式错误，或开启了 SN 校验但请求没带 sig。",
    112: "「授权IP」不匹配：请留空，或加入本机公网 IP。",
    113: "该 Key 没有开通「地点搜索」服务，请在配额分配里启用。",
    199: "该 Key 未启用 WebServiceAPI，创建 Key 时要勾选它。",
    311: "Key 格式错误，请重新复制（不要带空格或引号）。",
    312: "Key 来源未被授权，请检查白名单/IP 配置。",
}

_QUOTA_ERROR_HINTS: dict[int, str] = {
    120: "请求太频繁（每秒上限），稍等再试。",
    121: "该 Key 今日额度已用完：到控制台「配额管理 → 账户额度」分配地点搜索额度。",
    122: "该 Key 本月额度已用完：到控制台「配额管理」查看并调整额度。",
}


@dataclass(frozen=True)
class PlaceHit:
    """一条场地搜索结果，坐标已转成 WGS-84。"""

    external_id: str
    name: str
    category: str | None
    address: str | None
    district: str | None
    point: GeoPoint
    tel: str | None = None
    distance_m: int | None = None


@dataclass(frozen=True)
class TencentPlaceClient:
    key: str
    base_url: str = TENCENT_PLACE_URL
    timeout: float = 8.0
    client: httpx.Client | None = None
    provider: str = field(default="tencent", init=False)

    def __post_init__(self) -> None:
        if not self.key.strip():
            raise ValueError("腾讯地图 key 不能为空")

    def search(
        self,
        keyword: str,
        *,
        center: GeoPoint | None = None,
        radius_km: float = 5.0,
        city: str = DEFAULT_CITY,
        page_size: int = 20,
        page_index: int = 1,
    ) -> list[PlaceHit]:
        params: dict[str, Any] = {
            "keyword": keyword,
            "page_size": max(1, min(page_size, 20)),
            "page_index": max(1, page_index),
            "key": self.key,
            "output": "json",
        }
        if center is not None:
            radius_m = max(100, int(radius_km * 1000))
            # 腾讯的 nearby 边界用的是 GCJ-02：圆心也要先转，否则整体偏移几百米。
            gcj = wgs84_to_gcj02(center)
            params["boundary"] = (
                f"nearby({gcj.lat},{gcj.lng},{radius_m},1)"
            )
        else:
            params["boundary"] = f"region({city},0)"

        payload = self._request(params)
        status = payload.get("status")
        if status != 0:
            raise _error_for(status, payload, keyword)

        data = payload.get("data")
        if not isinstance(data, list):
            return []
        return [_to_hit(item) for item in data if isinstance(item, dict)]

    def _request(self, params: dict[str, Any]) -> dict[str, Any]:
        try:
            if self.client is not None:
                response = self.client.get(self.base_url, params=params)
            else:
                with httpx.Client(timeout=self.timeout) as owned_client:
                    response = owned_client.get(self.base_url, params=params)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise VenueSearchError(f"请求腾讯地点搜索失败：{exc}") from exc

        try:
            payload = response.json()
        except ValueError as exc:
            raise VenueSearchError("腾讯地点搜索返回的不是 JSON") from exc

        if not isinstance(payload, dict):
            raise VenueSearchError("腾讯地点搜索返回的格式不对")
        return payload


def _error_for(
    status: Any, payload: dict[str, Any], keyword: str
) -> VenueSearchError:
    message = str(payload.get("message") or "未知错误")
    hint = _KEY_ERROR_HINTS.get(status) if isinstance(status, int) else None
    if hint is not None:
        return VenueSearchError(f"腾讯地图鉴权失败（{status}）：{message}。{hint}")

    quota = _QUOTA_ERROR_HINTS.get(status) if isinstance(status, int) else None
    if quota is not None:
        return VenueSearchError(f"腾讯地图额度不足（{status}）：{message}。{quota}")

    return VenueSearchError(f"搜索「{keyword}」失败（{status}）：{message}")


def _to_hit(item: dict[str, Any]) -> PlaceHit:
    location = item.get("location")
    if not isinstance(location, dict):
        raise VenueSearchError("腾讯地点搜索结果缺少 location")

    try:
        gcj_lat = float(location["lat"])
        gcj_lng = float(location["lng"])
    except (KeyError, TypeError, ValueError) as exc:
        raise VenueSearchError("腾讯地点搜索返回的坐标不合法") from exc

    ad_info = item.get("ad_info")
    district = None
    if isinstance(ad_info, dict):
        district = _text(ad_info.get("district"))

    return PlaceHit(
        external_id=str(item.get("id") or ""),
        name=_text(item.get("title")) or "",
        category=_text(item.get("category")),
        address=_text(item.get("address")),
        district=district,
        point=gcj02_to_wgs84(GeoPoint(gcj_lat, gcj_lng)),
        tel=_text(item.get("tel")),
        distance_m=_int_or_none(item.get("_distance")),
    )


def place_client_from_settings(settings: Settings) -> TencentPlaceClient | None:
    """没配 key 就返回 None，调用方据此提示“先配 key 或先用种子场地”。"""
    if settings.tencent_map_key is None:
        return None
    return TencentPlaceClient(
        settings.tencent_map_key,
        base_url=settings.place_search_base_url,
        timeout=settings.place_timeout_seconds,
    )


def _text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value or None


def _int_or_none(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
