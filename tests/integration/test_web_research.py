from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.application.errors import WebSearchError, WebSearchUnavailableError
from app.application.web_research import (
    reset_daily_quota,
    web_research,
)
from app.infra.websearch import WebResult
from app.llm.client import ChatConfig

CONFIG = ChatConfig(base_url="http://llm.test/v1", model="test", api_key="k")


class FakeSearcher:
    def __init__(self, results: list[WebResult]) -> None:
        self.results = results
        self.calls: list[str] = []

    def search(self, query: str, *, max_results: int = 5) -> list[WebResult]:
        self.calls.append(query)
        return self.results[:max_results]


def _results() -> list[WebResult]:
    return [
        WebResult(
            title="番禺亲子活动",
            url="https://example.com/1",
            content="本周六 10:00 番禺区图书馆有亲子绘本活动",
        ),
        WebResult(
            title="广州演出资讯",
            url="https://example.com/2",
            content="下周末长隆有巡游",
        ),
    ]


@pytest.fixture(autouse=True)
def _reset_quota():
    reset_daily_quota()
    yield
    reset_daily_quota()


def test_leads_get_real_source_url(monkeypatch) -> None:
    def fake_chat_json(config, messages, client=None):
        return {
            "leads": [
                {
                    "title": "亲子绘本活动",
                    "start_at": "2026-11-28T10:00:00+08:00",
                    "venue_name": "番禺区图书馆",
                    "price_text": "免费",
                    "summary": "绘本共读",
                    "confidence": 0.8,
                    "source_index": 0,
                },
                {
                    "title": "编造的线索",
                    "start_at": None,
                    "confidence": 0.9,
                    "source_index": 9,
                },
            ]
        }

    monkeypatch.setattr(
        "app.application.web_research.chat_json", fake_chat_json
    )

    result = web_research(
        "番禺亲子活动",
        city_name="广州",
        searcher=FakeSearcher(_results()),
        llm_config=CONFIG,
        now=datetime(2026, 11, 20, tzinfo=timezone.utc),
    )

    assert len(result.leads) == 1
    lead = result.leads[0]
    assert lead.source_url == "https://example.com/1"
    assert lead.venue_name == "番禺区图书馆"
    assert lead.price_text == "免费"
    # 越界的 source_index 被丢弃，且给出提示。
    assert any("缺少有效来源" in warning for warning in result.warnings)


def test_no_results_gives_warning() -> None:
    result = web_research(
        "冷门查询",
        searcher=FakeSearcher([]),
        llm_config=CONFIG,
    )

    assert result.leads == ()
    assert result.warnings


def test_requires_searcher_and_llm() -> None:
    with pytest.raises(WebSearchUnavailableError):
        web_research("x", searcher=None, llm_config=CONFIG)
    with pytest.raises(WebSearchError):
        web_research("x", searcher=FakeSearcher([]), llm_config=None)


def test_daily_limit(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.application.web_research.chat_json",
        lambda *a, **k: {"leads": []},
    )
    searcher = FakeSearcher(_results())

    web_research("a", searcher=searcher, llm_config=CONFIG, daily_limit=1)

    with pytest.raises(WebSearchError) as excinfo:
        web_research("b", searcher=searcher, llm_config=CONFIG, daily_limit=1)
    assert "次数已用完" in str(excinfo.value)
