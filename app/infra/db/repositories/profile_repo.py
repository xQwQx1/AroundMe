"""用户画像仓储。"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

from app.domain.enums import BudgetLevel
from app.domain.geo import GeoPoint
from app.domain.models import UserProfile


class ProfileRepository:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def get(self, profile_id: str) -> UserProfile | None:
        row = self.conn.execute(
            "SELECT * FROM user_profile WHERE id = ?", (profile_id,)
        ).fetchone()
        return _row_to_profile(row) if row is not None else None

    def upsert(self, profile: UserProfile) -> None:
        interests = {tag: weight for tag, weight in profile.interests}
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")

        self.conn.execute(
            """INSERT INTO user_profile(
                   id, home_lat, home_lng, interests_json,
                   budget_level, default_radius_km, created_at, updated_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET
                   home_lat = excluded.home_lat,
                   home_lng = excluded.home_lng,
                   interests_json = excluded.interests_json,
                   budget_level = excluded.budget_level,
                   default_radius_km = excluded.default_radius_km,
                   updated_at = excluded.updated_at""",
            (
                profile.id,
                profile.home.lat if profile.home else None,
                profile.home.lng if profile.home else None,
                json.dumps(interests, ensure_ascii=False, sort_keys=True),
                profile.budget_level.value,
                profile.default_radius_km,
                now,
                now,
            ),
        )

    def get_or_create(
        self,
        profile_id: str,
        *,
        home: GeoPoint | None = None,
        radius_km: float = 5.0,
        budget_level: BudgetLevel = BudgetLevel.MEDIUM,
    ) -> UserProfile:
        existing = self.get(profile_id)
        if existing is not None:
            return existing

        profile = UserProfile(
            id=profile_id,
            home=home,
            interests=(),
            budget_level=budget_level,
            default_radius_km=radius_km,
        )
        self.upsert(profile)
        return profile


def _row_to_profile(row: sqlite3.Row) -> UserProfile:
    raw = json.loads(row["interests_json"] or "{}")
    interests = tuple(sorted((tag, float(weight)) for tag, weight in raw.items()))

    home = None
    if row["home_lat"] is not None and row["home_lng"] is not None:
        home = GeoPoint(float(row["home_lat"]), float(row["home_lng"]))

    return UserProfile(
        id=row["id"],
        home=home,
        interests=interests,
        budget_level=BudgetLevel(row["budget_level"]),
        default_radius_km=float(row["default_radius_km"]),
    )
