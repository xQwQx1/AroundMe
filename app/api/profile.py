"""画像与反馈接口的编排。"""

from __future__ import annotations

from fastapi import HTTPException

from app.api.schemas import FeedbackRequest, FeedbackResponse, ProfileOut
from app.application.profile_service import load_profile_context, record_feedback
from app.config import Settings
from app.domain.models import UserProfile


def load_profile(settings: Settings, profile_id: str) -> ProfileOut:
    context = load_profile_context(settings.database_path, profile_id)
    return _to_out(context.profile)


def submit_feedback(
    settings: Settings, request: FeedbackRequest
) -> FeedbackResponse:
    try:
        profile = record_feedback(
            settings.database_path,
            profile_id=request.profile_id,
            event_id=request.event_id,
            action=request.action,
        )
    except LookupError:
        raise HTTPException(
            status_code=404, detail=f"活动不存在：{request.event_id}"
        ) from None

    return FeedbackResponse(
        profile=_to_out(profile),
        action=request.action,
        event_id=request.event_id,
    )


def _to_out(profile: UserProfile) -> ProfileOut:
    return ProfileOut(
        id=profile.id,
        home_lat=profile.home.lat if profile.home else None,
        home_lng=profile.home.lng if profile.home else None,
        interests=dict(profile.interests),
        budget_level=profile.budget_level.value,
        default_radius_km=profile.default_radius_km,
    )
