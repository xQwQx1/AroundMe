from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.application.ingest import ingest_seed
from app.application.profile_service import load_profile_context, record_feedback
from app.infra.db.connection import connect
from app.infra.db.migrate import migrate

NOW = datetime(2026, 11, 12, 6, 0, tzinfo=timezone.utc)
GUANGZHOU_BBOX = (22.55, 112.95, 23.95, 114.05)


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "profile.db"
    migrate(path)
    ingest_seed(path, now=NOW, city_bbox=GUANGZHOU_BBOX)
    return path


def test_feedback_updates_interest_weights(db_path: Path) -> None:
    profile = record_feedback(
        db_path, profile_id="demo", event_id="seed-001", action="save", now=NOW
    )

    weights = dict(profile.interests)
    assert weights["爵士"] == pytest.approx(0.2)
    assert weights["演出"] == pytest.approx(0.2)


def test_feedback_adds_to_profile(db_path: Path) -> None:
    record_feedback(
        db_path, profile_id="demo", event_id="seed-001", action="save", now=NOW
    )

    with closing(connect(db_path)) as conn:
        count = conn.execute("SELECT COUNT(*) AS n FROM feedback").fetchone()["n"]

    assert count == 1


def test_context_includes_actions_and_popularity(db_path: Path) -> None:
    record_feedback(
        db_path, profile_id="demo", event_id="seed-001", action="save", now=NOW
    )

    context = load_profile_context(db_path, "demo")

    assert context.seen_actions == {"seed-001": "save"}
    assert context.popularity["seed-001"] == pytest.approx(1.0)


def test_hide_after_save_removes_weight(db_path: Path) -> None:
    record_feedback(
        db_path, profile_id="demo", event_id="seed-001", action="save", now=NOW
    )
    profile = record_feedback(
        db_path, profile_id="demo", event_id="seed-001", action="hide", now=NOW
    )

    assert "爵士" not in dict(profile.interests)


def test_unknown_event_raises(db_path: Path) -> None:
    with pytest.raises(LookupError):
        record_feedback(
            db_path, profile_id="demo", event_id="nope", action="save", now=NOW
        )
