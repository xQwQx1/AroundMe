"""腾讯位置服务地理编码适配器。

接口：https://apis.map.qq.com/ws/geocoder/v1/?address=...&key=...&output=json

两个关键约定：
1. 腾讯返回的是 GCJ-02 坐标，这里转换成项目统一的 WGS-84 再往外传；
2. 只负责“文本 → 坐标”，不做城市范围判断，那属于应用层的职责。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import httpx

from app.application.errors import GeocodingError, LocationNotFoundError
from app.application.geocoding import GeocodeHit
from app.config import Settings
from app.domain.geo import GeoPoint, gcj02_to_wgs84

TENCENT_GEOCODE_URL = "https://apis.map.qq.com/ws/geocoder/v1/"

# 鉴权类错误：不是“查无此地”，而是 Key 配置问题，提示要能直接照做。
_KEY_ERROR_HINTS: dict[int, str] = {
    110: "服务端调用被「域名白名单」拦了：请把控制台 Key 的域名白名单留空（它只用于浏览器 JSONP）。",
    111: "Key 格式错误，或开启了 SN 校验但请求没带 sig；不想算签名就先关掉 SN 校验。",
    112: "「授权IP」不匹配：请留空，或加入本机公网 IP；127.0.0.1 不是服务端出口 IP。",
    113: "该 Key 没有开通「地址解析」服务，请在控制台的配额分配里启用。",
    114: "该 Key 没有开通「地址解析」服务，请在控制台的配额分配里启用。",
    190: "请求来源未被授权，请检查 Key 的配额分配。",
    199: "该 Key 未启用 WebServiceAPI，创建 Key 时要勾选它。",
    311: "Key 格式错误，请重新复制（不要带空格或引号）。",
    312: "Key 来源未被授权，请检查白名单/IP 配置。",
}

# 限额类错误：Key 本身没问题，是额度/频率用完了。
_QUOTA_ERROR_HINTS: dict[int, str] = {
    120: "请求太频繁（每秒上限），稍等再试，或降低并发。",
    121: "该 Key 今日额度已用完：到控制台「配额管理 → 账户额度」给这个 Key 分配地址解析额度；新账号还需先完成实名认证。",
    122: "该 Key 本月额度已用完：到控制台「配额管理」查看并调整额度。",
}

# 腾讯的地址解析比较严格：“珠江新城”会报 348 参数错误，
# 补上城市名（“广州珠江新城”）就能解析。这两个状态值得补全后重试。
_RETRY_WITH_CITY_STATUS = {347, 348}


@dataclass(frozen=True)
class TencentGeocoder:
    key: str
    base_url: str = TENCENT_GEOCODE_URL
    timeout: float = 5.0
    client: httpx.Client | None = None
    provider: str = field(default="tencent", init=False)

    def __post_init__(self) -> None:
        if not self.key.strip():
            raise ValueError("腾讯地图 key 不能为空")

    def geocode(self, text: str, *, city: str | None = None) -> GeocodeHit:
        payload = self._request(self._params(text))
        status = payload.get("status")

        # 地标名太短时腾讯会报 347/348；补上“广州市”再试一次，成功率很高。
        # 注意两点：
        # 1. 不能只补“广州”（“广州广州塔”会被解析成广州市中心）；
        # 2. 不要带 region/region_fix，否则“广州塔”会被模糊匹配到“广州市”。
        if (
            status in _RETRY_WITH_CITY_STATUS
            and city
            and not text.startswith(f"{city}市")
        ):
            payload = self._request(self._params(f"{city}市{text}"))
            status = payload.get("status")

        if status != 0:
            message = str(payload.get("message") or "未知错误")
            hint = (
                _KEY_ERROR_HINTS.get(status)
                if isinstance(status, int)
                else None
            )
            if hint is not None:
                raise GeocodingError(
                    f"腾讯地图鉴权失败（{status}）：{message}。{hint}"
                )

            quota_hint = (
                _QUOTA_ERROR_HINTS.get(status)
                if isinstance(status, int)
                else None
            )
            if quota_hint is not None:
                raise GeocodingError(
                    f"腾讯地图额度不足（{status}）：{message}。{quota_hint}"
                )

            if status in _RETRY_WITH_CITY_STATUS:
                raise LocationNotFoundError(
                    f"没有找到「{text}」（{message}）。"
                    f"试试写得更具体，例如「{city or ''}天河区{text}」。"
                )
            raise LocationNotFoundError(f"没有找到「{text}」：{message}")

        result = payload.get("result")
        if not isinstance(result, dict):
            raise GeocodingError("腾讯地图没有返回 result")

        return _to_hit(result)

    def _params(self, address: str) -> dict[str, Any]:
        return {
            "address": address,
            "key": self.key,
            "output": "json",
        }

    def _request(self, params: dict[str, Any]) -> dict[str, Any]:
        try:
            if self.client is not None:
                response = self.client.get(self.base_url, params=params)
            else:
                with httpx.Client(timeout=self.timeout) as owned_client:
                    response = owned_client.get(self.base_url, params=params)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise GeocodingError(f"请求腾讯地图失败：{exc}") from exc

        try:
            payload = response.json()
        except ValueError as exc:
            raise GeocodingError("腾讯地图返回的不是 JSON") from exc

        if not isinstance(payload, dict):
            raise GeocodingError("腾讯地图返回的格式不对")
        return payload


def _to_hit(result: dict[str, Any]) -> GeocodeHit:
    location = result.get("location")
    if not isinstance(location, dict):
        raise GeocodingError("腾讯地图返回结果缺少 location")

    try:
        gcj_lat = float(location["lat"])
        gcj_lng = float(location["lng"])
    except (KeyError, TypeError, ValueError) as exc:
        raise GeocodingError("腾讯地图返回的坐标不合法") from exc

    point = gcj02_to_wgs84(GeoPoint(gcj_lat, gcj_lng))
    ad_info = result.get("ad_info")
    district = None
    city_name = None
    if isinstance(ad_info, dict):
        district = _text(ad_info.get("district"))
        city_name = _text(ad_info.get("city"))

    return GeocodeHit(
        point=point,
        formatted_address=_text(result.get("title")),
        district=district,
        city=city_name,
        reliability=_int_or_none(result.get("reliability")),
        level=_int_or_none(result.get("level")),
    )


def geocoder_from_settings(settings: Settings) -> TencentGeocoder | None:
    """没配 key 就返回 None，让调用方走“未启用”的分支。"""
    if settings.tencent_map_key is None:
        return None
    return TencentGeocoder(
        settings.tencent_map_key,
        base_url=settings.geocode_base_url,
        timeout=settings.geocode_timeout_seconds,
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
