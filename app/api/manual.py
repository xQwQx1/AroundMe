"""手动入库接口。"""

from __future__ import annotations

from app.api.schemas import ManualEventRequest, ManualEventResponse
from app.application.manual import ManualEventInput, save_manual_event
from app.config import Settings
from app.infra.geocoding import geocoder_from_settings


def save_event(
    settings: Settings, request: ManualEventRequest
) -> ManualEventResponse:
    data = ManualEventInput(
        title=request.title,
        start_at=request.start_at,
        end_at=request.end_at,
        summary=request.summary,
        venue_name=request.venue_name,
        address=request.address,
        city=request.city,
        price_min_cents=request.price_min_cents,
        price_max_cents=request.price_max_cents,
        is_free=request.is_free,
        tags=tuple(request.tags),
        booking_url=request.booking_url,
        organizer=request.organizer,
        source_url=request.source_url,
        location_text=request.location_text,
    )
    result = save_manual_event(
        settings.database_path,
        settings.city,
        data,
        geocoder=geocoder_from_settings(settings),
    )

    return ManualEventResponse(
        event_id=result.event_id,
        created=result.created,
        merged=result.merged,
        geocoded=result.geocoded,
    )
