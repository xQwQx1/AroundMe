"""路线规划接口。"""

from __future__ import annotations

from app.api.schemas import (
    RoutePointOut,
    RouteRequest,
    RouteResponse,
    RouteStepOut,
)
from app.application.routing import MODE_LABELS, plan_route
from app.config import Settings
from app.domain.geo import GeoPoint
from app.infra.geocoding import geocoder_from_settings
from app.infra.routing import route_client_from_settings


def run_route(settings: Settings, request: RouteRequest) -> RouteResponse:
    origin = (
        GeoPoint(request.origin_lat, request.origin_lng)
        if request.origin_lat is not None and request.origin_lng is not None
        else None
    )
    destination = (
        GeoPoint(request.destination_lat, request.destination_lng)
        if request.destination_lat is not None
        and request.destination_lng is not None
        else None
    )

    plan = plan_route(
        settings.database_path,
        settings.city,
        client=route_client_from_settings(settings),
        origin=origin,
        origin_text=request.origin_text,
        destination=destination,
        destination_text=request.destination_text,
        mode=request.mode,
        geocoder=geocoder_from_settings(settings),
    )

    return RouteResponse(
        mode=plan.mode,
        mode_label=MODE_LABELS.get(plan.mode, plan.mode),
        distance_km=plan.distance_km,
        duration_min=plan.duration_min,
        origin=RoutePointOut(
            lat=plan.origin.lat, lng=plan.origin.lng, label=plan.origin_label
        ),
        destination=RoutePointOut(
            lat=plan.destination.lat,
            lng=plan.destination.lng,
            label=plan.destination_label,
        ),
        steps=[
            RouteStepOut(
                instruction=step.instruction,
                distance_m=step.distance_m,
                duration_s=step.duration_s,
            )
            for step in plan.steps
        ],
    )
