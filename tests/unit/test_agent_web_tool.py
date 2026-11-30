from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from app.agent.tools import ToolContext, execute_tool
from app.config import GUANGZHOU
from app.infra.websearch import WebResult

NOW = datetime(2026, 11, 22, 2, 0, tzinfo=timezone.utc)


class FakeSearcher:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def search(self, query: str, *, max_results: int = 5) -> list[WebResult]:
        self.calls.append(query)
        return [
            WebResult(
                title="广州新展",
                url="https://example.com/show",
                content="11 月在广州美术馆有新展",
            )
        ]


def _context(**overrides) -> ToolContext:
    values = {
        "db_path": Path("unused.db"),
        "city": GUANGZHOU,
        "now": NOW,
    }
    values.update(overrides)
    return ToolContext(**values)


def test_web_search_is_blocked_when_toggle_off() -> None:
    searcher = FakeSearcher()
    result = execute_tool(
        "web_search",
        {"query": "广州 新展"},
        _context(web_searcher=searcher, allow_web=False),
    )

    assert "未开启" in result["error"]
    assert searcher.calls == []


def test_web_search_returns_results_when_allowed() -> None:
    searcher = FakeSearcher()
    result = execute_tool(
        "web_search",
        {"query": "广州 新展"},
        _context(web_searcher=searcher, allow_web=True),
    )

    assert result["count"] == 1
    assert result["results"][0]["url"] == "https://example.com/show"
    assert searcher.calls == ["广州 新展"]


def test_web_search_without_key_returns_error() -> None:
    result = execute_tool(
        "web_search",
        {"query": "广州 新展"},
        _context(web_searcher=None, allow_web=True),
    )

    assert "Tavily" in result["error"]
