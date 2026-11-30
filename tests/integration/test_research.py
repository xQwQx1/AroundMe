from __future__ import annotations

import re
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.application.research import research_events
from app.application.search import search_events
from app.domain.geo import GeoPoint
from app.domain.models import UserQuery, compute_content_hash
from app.infra.db.connection import connect
from app.infra.db.migrate import migrate
from app.infra.db.repositories.event_repo import EventRepository
from app.llm.client import ChatConfig
from tests.factories import make_event, make_raw_record, make_source

CONFIG = ChatConfig(base_url="http://llm.test/v1", model="test-model", api_key="k")
CENTER = GeoPoint(23.1291, 113.2644)
NOW = datetime(2026, 11, 20, 2, 0, tzinfo=timezone.utc)
START = datetime(2026, 11, 22, 20, 0, tzinfo=timezone.utc)
TAGS = ("爵士", "音乐", "展览", "亲子")


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "research.db"
    migrate(path)
    with closing(connect(path)) as conn:
        with conn:
            repo = EventRepository(conn)
            repo.ensure_source(source_id="seed", name="测试种子", kind="seed")
            for event_id, title, tags in (
                ("e1", "爵士三重奏夜", ("爵士", "音乐")),
                ("e2", "城市摄影展", ("展览",)),
                ("e3", "亲子绘本剧", ("亲子",)),
            ):
                event = make_event(
                    id=event_id,
                    title=title,
                    start_at=START,
                    end_at=START + timedelta(hours=2),
                    tags=tags,
                    sources=(
                        make_source(
                            source_id="seed",
                            external_id=event_id,
                            raw_record_id=f"raw-{event_id}",
                            source_url=None,
                        ),
                    ),
                )
                payload = {"title": title, "external_id": event_id}
                repo.save(
                    event,
                    [
                        make_raw_record(
                            id=f"raw-{event_id}",
                            source_id="seed",
                            external_id=event_id,
                            payload=payload,
                            content_hash=compute_content_hash(payload),
                        )
                    ],
                )
    return path


def _query(limit: int = 10) -> UserQuery:
    return UserQuery(
        center=CENTER,
        city="广州",
        radius_km=5,
        interests=(),
        limit=limit,
    )


def _fake_chat_json(monkeypatch) -> None:
    def fake(config, messages, client=None):
        system = messages[0]["content"]
        if "活动检索助手" in system:
            return {
                "keywords": ["爵士", "现场"],
                "interests": ["音乐"],
                "reason": "用户想听现场音乐",
            }
        ids = re.findall(r"id=([^｜]+)", system)
        return {
            "judgments": [
                {
                    "id": ids[0],
                    "relevance": 0.92,
                    "verdict": "recommend",
                    "reason": "正是用户想听的现场",
                }
            ]
        }

    monkeypatch.setattr("app.llm.research.chat_json", fake)


def test_research_without_llm_falls_back_to_plain_search(db_path: Path) -> None:
    result = research_events(
        db_path,
        "想听点音乐",
        _query(),
        llm_config=None,
        tags=TAGS,
        now=NOW,
    )

    assert result.judged is False
    assert result.expanded_terms == ()
    assert all(item.relevance is None for item in result.items)
    assert result.items == tuple(result.items)
    assert len(result.items) == len(search_events(db_path, _query(), now=NOW).items)


def test_research_expands_and_judges(db_path: Path, monkeypatch) -> None:
    _fake_chat_json(monkeypatch)

    result = research_events(
        db_path,
        "想听点现场音乐",
        _query(),
        llm_config=CONFIG,
        tags=TAGS,
        now=NOW,
    )

    assert result.judged is True
    # 关键词“现场”“爵士”没有直接对应标签，靠“音乐”扩出来。
    assert "音乐" in result.expanded_terms

    first = result.items[0]
    assert first.relevance == pytest.approx(0.92)
    assert first.verdict == "recommend"
    assert first.reason
    # 判定过的排在最前面。
    assert result.items[1].relevance is None


def test_research_respects_limit(db_path: Path, monkeypatch) -> None:
    _fake_chat_json(monkeypatch)

    result = research_events(
        db_path,
        "想听点现场音乐",
        _query(limit=1),
        llm_config=CONFIG,
        tags=TAGS,
        now=NOW,
    )

    assert len(result.items) == 1
