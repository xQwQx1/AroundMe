"""场地接口：找附近公园/动物园/电影院，以及按当前位置在线刷新。"""

from __future__ import annotations

from urllib.parse import quote

from app.api.schemas import (
    VenueListResponse,
    VenueOut,
    VenueQueryRequest,
    VenueRefreshResponse,
)
from app.application.geocoding import Geocoder, geocode_text
from app.application.venue_service import (
    VenueHit,
    nearby_venues,
    refresh_venues,
    venue_categories,
)
from app.config import Settings
from app.domain.geo import GeoPoint, wgs84_to_gcj02
from app.infra.geocoding import geocoder_from_settings

MAP_MARKER_URL = "https://uri.amap.com/marker"


def list_venues(
    settings: Settings,
    request: VenueQueryRequest,
    *,
    geocoder: Geocoder | None = None,
) -> VenueListResponse:
    center, label = _resolve_center(settings, request, geocoder)
    hits = _nearby(settings, request, center)
    return _response(settings, hits, label, center)


def refresh_venue_list(
    settings: Settings,
    request: VenueQueryRequest,
    *,
    geocoder: Geocoder | None = None,
) -> VenueRefreshResponse:
    """先在线抓一批场地入库，再返回刷新后的列表。

    返回列表而不是只返回数量：用户点完“刷新”最想看到的就是结果。
    """
    center, label = _resolve_center(settings, request, geocoder)
    result = refresh_venues(
        settings,
        center=center,
        radius_km=request.radius_km,
        categories=tuple(request.categories),
    )
    hits = _nearby(settings, request, center)
    base = _response(settings, hits, label, center)

    return VenueRefreshResponse(
        **base.model_dump(),
        fetched=result.fetched,
        inserted=result.inserted,
        updated=result.updated,
    )


def _nearby(
    settings: Settings, request: VenueQueryRequest, center: GeoPoint
) -> list[VenueHit]:
    return nearby_venues(
        settings.database_path,
        center=center,
        radius_km=request.radius_km,
        categories=tuple(request.categories),
        limit=request.limit,
        city=settings.city.name,
    )


def _resolve_center(
    settings: Settings,
    request: VenueQueryRequest,
    geocoder: Geocoder | None,
) -> tuple[GeoPoint, str | None]:
    if request.location_text:
        provider = (
            geocoder if geocoder is not None else geocoder_from_settings(settings)
        )
        located = geocode_text(
            settings.database_path,
            settings.city,
            request.location_text,
            geocoder=provider,
        )
        return located.point, located.formatted_address or located.query

    if request.lat is not None and request.lng is not None:
        return GeoPoint(request.lat, request.lng), None

    city = settings.city
    return GeoPoint(city.center_lat, city.center_lng), None


def _response(
    settings: Settings,
    hits: list[VenueHit],
    label: str | None,
    center: GeoPoint,
) -> VenueListResponse:
    categories = [
        name for name, _count in venue_categories(
            settings.database_path, city=settings.city.name
        )
    ]
    return VenueListResponse(
        count=len(hits),
        items=[_to_out(hit) for hit in hits],
        categories=categories,
        location_label=label,
        center_lat=center.lat,
        center_lng=center.lng,
    )


def _to_out(hit: VenueHit) -> VenueOut:
    venue = hit.venue
    return VenueOut(
        id=venue.id,
        name=venue.name,
        category=venue.category,
        address=venue.address,
        district=venue.district,
        tel=venue.tel,
        lat=venue.geo.lat,
        lng=venue.geo.lng,
        distance_km=round(hit.distance_km, 3),
        is_free=venue.is_free,
        tags=list(venue.tags),
        map_url=_map_url(venue.name, venue.geo),
        source_id=venue.source_id,
    )


def _map_url(name: str, point: GeoPoint) -> str:
    """生成一个“打开地图看看”的链接。

    高德/腾讯的 URI 都吃 GCJ-02，所以这里把库里的 WGS-84 转回去，
    避免点开地图后位置偏出四五百米。
    """
    gcj = wgs84_to_gcj02(point)
    return (
        f"{MAP_MARKER_URL}?position={gcj.lng:.6f},{gcj.lat:.6f}"
        f"&name={quote(name)}&src=aroundme&coordinate=gaode&callnative=1"
    )
