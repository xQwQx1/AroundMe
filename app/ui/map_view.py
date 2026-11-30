"""地图组件。

为什么地图用 Leaflet + OSM：不需要地图 key，也不会因为某家地图的授权
把整个页面卡住；腾讯 key 只用于地理编码和地点搜索。

定位不在这个文件里：Streamlit 组件跑在 iframe 中，改不了父页面地址，
所以“使用我的位置”改成 API 的 `/locate` 页面（见 app/api/locate.py）。
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from functools import lru_cache
from pathlib import Path

import streamlit as st

from app.domain.geo import GeoPoint, wgs84_to_gcj02

MAP_HEIGHT = 420
_VENDOR = Path(__file__).parent / "vendor"


@lru_cache(maxsize=1)
def _leaflet_assets() -> tuple[str, str]:
    """把 Leaflet 内联进 iframe，避免 CDN 被墙时地图整块空白。"""
    css = (_VENDOR / "leaflet.css").read_text(encoding="utf-8")
    js = (_VENDOR / "leaflet.js").read_text(encoding="utf-8")
    return css, js


def render_map(
    center: GeoPoint,
    radius_km: float,
    *,
    events: Sequence[dict] = (),
    venues: Sequence[dict] = (),
    tiles: str = "gaode",
    height: int = MAP_HEIGHT,
    center_label: str = "搜索中心",
) -> None:
    """画一张“圆心 + 半径 + 活动 + 场地”的地图。

    tiles="gaode" 用高德底图（中文建筑/POI，GCJ-02），"osm" 用 OpenStreetMap（WGS-84）。
    高德底图不是官方授权的瓦片服务，个人自用可以；对外请换腾讯/高德 JS API。
    """
    gcj = tiles == "gaode"
    center_point = wgs84_to_gcj02(center) if gcj else center

    payload = {
        "center": {"lat": center_point.lat, "lng": center_point.lng},
        "radius": int(radius_km * 1000),
        "tiles": tiles,
        "centerLabel": center_label,
        "events": [_point(item, "event", gcj) for item in events],
        "venues": [_point(item, "venue", gcj) for item in venues],
    }
    css, js = _leaflet_assets()
    html = (
        _MAP_TEMPLATE.replace("__LEAFLET_CSS__", css)
        .replace("__LEAFLET_JS__", js)
        .replace("__DATA__", json.dumps(payload, ensure_ascii=False))
    )
    st.components.v1.html(html, height=height)


def _point(item: dict, kind: str, gcj: bool) -> dict | None:
    lat, lng = item.get("lat"), item.get("lng")
    if lat is None or lng is None:
        return None
    if gcj:
        converted = wgs84_to_gcj02(GeoPoint(lat, lng))
        lat, lng = converted.lat, converted.lng
    return {
        "kind": kind,
        "name": item.get("name") or item.get("title") or "",
        "lat": lat,
        "lng": lng,
        "note": item.get("address")
        or item.get("venue_name")
        or item.get("district")
        or "",
    }


_MAP_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8" />
<style>__LEAFLET_CSS__</style>
<style>
  html, body { margin: 0; padding: 0; }
  #map { height: 400px; width: 100%; border-radius: 8px; }
  .legend { font: 12px/1.5 sans-serif; background: #fff; padding: 6px 8px;
            border-radius: 6px; box-shadow: 0 1px 4px rgba(0,0,0,.3); }
  .dot { display: inline-block; width: 10px; height: 10px;
         border-radius: 50%; margin-right: 4px; }
</style>
</head>
<body>
<div id="map"></div>
<script>__LEAFLET_JS__</script>
<script>
  const DATA = __DATA__;
  const map = L.map('map').setView([DATA.center.lat, DATA.center.lng], 14);
  const gaode = DATA.tiles === 'gaode';
  const tileUrl = gaode
    ? 'https://webrd0{s}.is.autonavi.com/appmaptile?lang=zh_cn&size=1&scale=1&style=8&x={x}&y={y}&z={z}'
    : 'https://tile.openstreetmap.org/{z}/{x}/{y}.png';
  L.tileLayer(tileUrl, {
    maxZoom: 19,
    subdomains: gaode ? '1234' : 'abc',
    attribution: gaode ? '&copy; 高德地图' : '&copy; OpenStreetMap'
  }).addTo(map);

  L.circle([DATA.center.lat, DATA.center.lng], {
    radius: DATA.radius, color: '#1f77b4', weight: 1,
    fillColor: '#1f77b4', fillOpacity: 0.06
  }).addTo(map);

  L.circleMarker([DATA.center.lat, DATA.center.lng], {
    radius: 7, color: '#1f77b4', fillColor: '#1f77b4', fillOpacity: 1
  }).addTo(map).bindPopup(String(DATA.centerLabel || '搜索中心'));

  function markerColor(kind) {
    return kind === 'event' ? '#d62728' : '#2ca02c';
  }
  const layers = { event: [], venue: [] };
  DATA.events.concat(DATA.venues).forEach(function (p) {
    if (p.lat == null || p.lng == null) return;
    const m = L.circleMarker([p.lat, p.lng], {
      radius: 6, color: markerColor(p.kind),
      fillColor: markerColor(p.kind), fillOpacity: 0.85
    }).addTo(map);
    m.bindPopup('<b>' + p.name + '</b><br/>' + (p.note || ''));
    layers[p.kind].push(m);
  });

  const legend = L.control({position: 'bottomright'});
  legend.onAdd = function () {
    const div = L.DomUtil.create('div', 'legend');
    div.innerHTML =
      '<div><span class="dot" style="background:#d62728"></span>活动 ' +
      layers.event.length + '</div>' +
      '<div><span class="dot" style="background:#2ca02c"></span>场地 ' +
      layers.venue.length + '</div>';
    return div;
  };
  legend.addTo(map);
</script>
</body>
</html>
"""
