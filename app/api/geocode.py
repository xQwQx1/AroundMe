"""地理编码接口：地点文本 → 坐标。

单独暴露一个接口有两个好处：
1. 前端可以先展示“我理解成了哪个地址”，让用户确认；
2. 搜索接口不必每次都重复解析同一句地点（结果会进缓存）。
"""

from __future__ import annotations

from app.api.schemas import GeocodeRequest, GeocodeResponse
from app.application.geocoding import Geocoder, geocode_text
from app.config import Settings
from app.infra.geocoding import geocoder_from_settings


def run_geocode(
    settings: Settings,
    request: GeocodeRequest,
    *,
    geocoder: Geocoder | None = None,
) -> GeocodeResponse:
    provider = geocoder if geocoder is not None else geocoder_from_settings(settings)
    result = geocode_text(
        settings.database_path,
        settings.city,
        request.text,
        geocoder=provider,
    )

    return GeocodeResponse(
        query=result.query,
        lat=result.point.lat,
        lng=result.point.lng,
        formatted_address=result.formatted_address,
        district=result.district,
        source=result.source,
        provider=result.provider,
    )
