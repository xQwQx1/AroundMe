from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.llm.schema import ExtractedEvent, WebLead


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2026.11.21+08:00", datetime(2026, 11, 21, tzinfo=timezone(timedelta(hours=8)))),
        ("2026/11/21", datetime(2026, 11, 21)),
        ("2026年11月21日", datetime(2026, 11, 21)),
        ("2026-11-21 19:30", datetime(2026, 11, 21, 19, 30)),
        (None, None),
    ],
)
def test_web_lead_accepts_common_date_formats(raw, expected) -> None:
    lead = WebLead(title="测试", start_at=raw)

    assert lead.start_at == expected


def test_extracted_event_accepts_dotted_datetime() -> None:
    event = ExtractedEvent(
        title="测试活动",
        start_at="2026.11.21+08:00",
        end_at="2026.11.21T22:00:00+08:00",
    )

    assert event.start_at.year == 2026
    assert event.start_at.tzinfo is not None
    assert event.end_at is not None
