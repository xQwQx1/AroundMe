"""页面上的“中心点”选择规则（纯函数，方便单测）。

一个页面同时可能有三个中心点：用户当前定位/选的区域、上一次搜索返回的圆心、
城市中心。规则不写清楚，就会出现“换了区、地图却没动”的情况。
优先级：用户当前定位 > 最近一次搜索的圆心 > 城市中心。
"""

from __future__ import annotations

from collections.abc import Sequence


def pick_center(
    geo: tuple[float, float] | None,
    geo_label: str | None,
    payloads: Sequence[dict | None],
    *,
    city_center: tuple[float, float],
    city_label: str = "城市中心",
) -> tuple[str, float, float]:
    """返回 (标签, 纬度, 经度)。"""
    if geo:
        lat, lng = float(geo[0]), float(geo[1])
        return (geo_label or "当前定位", lat, lng)

    for payload in payloads:
        if not payload:
            continue
        lat, lng = payload.get("center_lat"), payload.get("center_lng")
        if lat is None or lng is None:
            continue
        label = payload.get("location_label") or "上次搜索的位置"
        return (str(label), float(lat), float(lng))

    return (city_label, float(city_center[0]), float(city_center[1]))


def pick_map_center(
    geo: tuple[float, float] | None,
    geo_label: str | None,
    payloads: Sequence[dict | None],
    *,
    location_text: str | None = None,
    city_center: tuple[float, float],
    city_label: str = "城市中心",
) -> tuple[str, float, float]:
    """地图中心：手填地点优先，其余同 pick_center。

    手填地点由服务端解析成坐标，客户端只有搜索返回的圆心可用。
    这时候如果还按“区域中心”画，就会出现“结果在番禺、地图在越秀”。
    """
    if location_text:
        for payload in payloads:
            if not payload:
                continue
            lat, lng = payload.get("center_lat"), payload.get("center_lng")
            if lat is None or lng is None:
                continue
            label = payload.get("location_label") or location_text
            return (str(label), float(lat), float(lng))

    return pick_center(
        geo,
        geo_label,
        payloads,
        city_center=city_center,
        city_label=city_label,
    )


def parse_coords(text: str) -> tuple[float, float] | None:
    """解析 "22.9380,113.3840"（也接受中文逗号）。"""
    parts = text.replace("，", ",").split(",")
    if len(parts) != 2:
        return None
    try:
        lat, lng = float(parts[0]), float(parts[1])
    except ValueError:
        return None
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        return None
    return lat, lng
