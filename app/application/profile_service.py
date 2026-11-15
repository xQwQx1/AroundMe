"""画像编排：读画像和反馈历史，处理一次反馈。

API 层只负责把 HTTP 请求转成一次调用，
EMA 计算在领域层，读写连接在这里管理。
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from app.application.errors import DatabaseNotReadyError
from app.domain.models import UserProfile
from app.domain.profile import apply_feedback
from app.infra.db.connection import connect
from app.infra.db.repositories.event_repo import EventRepository
from app.infra.db.repositories.feedback_repo import FeedbackRepository
from app.infra.db.repositories.profile_repo import ProfileRepository


@dataclass(frozen=True)
class ProfileContext:
    profile: UserProfile
    seen_actions: dict[str, str]
    popularity: dict[str, float]


def load_profile_context(
    db_path: Path | str, profile_id: str
) -> ProfileContext:
    path = Path(db_path)
    if not path.exists():
        raise DatabaseNotReadyError(f"数据库不存在：{path}")

    conn = connect(path)
    try:
        with conn:
            profile = ProfileRepository(conn).get_or_create(profile_id)
            feedback = FeedbackRepository(conn)
            actions = feedback.latest_actions(profile_id)
            popularity = feedback.popularity()
    except sqlite3.Error as exc:
        raise DatabaseNotReadyError("数据库尚未初始化，请先运行 init-db") from exc
    finally:
        conn.close()

    return ProfileContext(
        profile=profile, seen_actions=actions, popularity=popularity
    )


def record_feedback(
    db_path: Path | str,
    *,
    profile_id: str,
    event_id: str,
    action: str,
    now: datetime | None = None,
) -> UserProfile:
    """记录反馈并更新画像。活动不存在时抛 LookupError。"""
    path = Path(db_path)
    if not path.exists():
        raise DatabaseNotReadyError(f"数据库不存在：{path}")

    conn = connect(path)
    try:
        with conn:
            event = EventRepository(conn).get_event(event_id)
            if event is None:
                raise LookupError(event_id)

            profiles = ProfileRepository(conn)
            profile = profiles.get_or_create(profile_id)
            updated = apply_feedback(profile, event, action)
            profiles.upsert(updated)
            FeedbackRepository(conn).record(
                profile_id=profile_id,
                event_id=event_id,
                action=action,
                now=now,
            )
    except sqlite3.Error as exc:
        raise DatabaseNotReadyError("数据库尚未初始化，请先运行 init-db") from exc
    finally:
        conn.close()

    return updated
