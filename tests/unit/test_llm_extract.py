from __future__ import annotations

import json
from datetime import datetime, timezone

import httpx
import pytest

from app.llm.client import ChatConfig
from app.llm.errors import LlmError
from app.llm.extract import extract_event_from_text
from app.llm.prompts import build_event_messages

CONFIG = ChatConfig(base_url="http://llm.test/v1", model="test-model", api_key="k")

BASE_EVENT = {
    "title": "广州爵士夜",
    "summary": "",
    "start_at": "2026-11-20T20:00:00",
    "end_at": "2026-11-20T22:00:00",
    "venue_name": "广州大剧院",
    "address": "天河区珠江西路1号",
    "city": "广州",
    "price_min_yuan": 180,
    "price_max_yuan": 280,
    "is_free": False,
    "tags": ["爵士", "演出", "爵士"],
    "booking_url": None,
    "organizer": "广州大剧院",
    "confidence": 0.9,
}


def _extract(payload: dict, **kwargs):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": json.dumps(payload, ensure_ascii=False)}}
                ]
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        return extract_event_from_text(
            kwargs.pop("text", "活动介绍"), llm_config=CONFIG, client=client, **kwargs
        )


def test_extracts_event_fields() -> None:
    result = _extract(BASE_EVENT)
    event = result.event

    assert event.title == "广州爵士夜"
    assert event.price_min_cents == 18000
    assert event.price_max_cents == 28000
    assert not event.is_free
    assert event.tags == ["爵士", "演出"]
    assert event.confidence == 0.9


def test_naive_datetime_gets_city_timezone() -> None:
    result = _extract(BASE_EVENT)

    offset = result.event.start_at.utcoffset()
    assert offset is not None
    assert offset.total_seconds() == 8 * 3600


def test_free_event_is_normalized() -> None:
    payload = {
        **BASE_EVENT,
        "price_min_yuan": 0,
        "price_max_yuan": 0,
        "is_free": True,
    }

    event = _extract(payload).event

    assert event.is_free
    assert event.price_min_cents == 0
    assert event.price_max_cents == 0


def test_missing_title_raises() -> None:
    payload = {**BASE_EVENT, "title": None}

    with pytest.raises(LlmError, match="活动名称"):
        _extract(payload)


def test_missing_start_time_raises() -> None:
    payload = {**BASE_EVENT, "start_at": None}

    with pytest.raises(LlmError, match="开始时间"):
        _extract(payload)


def test_end_before_start_raises() -> None:
    payload = {**BASE_EVENT, "end_at": "2026-11-20T19:00:00"}

    with pytest.raises(LlmError, match="不合法"):
        _extract(payload)


def test_missing_city_produces_warning() -> None:
    payload = {**BASE_EVENT, "city": None, "venue_name": None, "address": None}

    result = _extract(payload)

    assert any("城市" in warning for warning in result.warnings)
    assert any("地点" in warning for warning in result.warnings)


def test_prompt_includes_current_time() -> None:
    moment = datetime(2026, 11, 17, 12, 30, tzinfo=timezone.utc)
    messages = build_event_messages(
        "本周六有演出", now=moment, timezone_name="Asia/Shanghai"
    )

    system = messages[0]["content"]
    assert "当前时间：2026-11-17 20:30" in system
    assert "不要写过去的年份" in system


def test_past_start_time_produces_warning() -> None:
    result = _extract(BASE_EVENT, now=datetime(2027, 1, 1, tzinfo=timezone.utc))

    assert any("过去" in warning for warning in result.warnings)
