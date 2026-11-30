from __future__ import annotations

import httpx
import pytest

from app.application.errors import WebSearchError
from app.infra.websearch import TavilyClient


def _client(handler) -> TavilyClient:
    return TavilyClient(
        "test-key", client=httpx.Client(transport=httpx.MockTransport(handler))
    )


def test_search_parses_results() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = request.read().decode()
        assert "test-key" in body
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "title": "广州爵士周末",
                        "url": "https://example.com/jazz",
                        "content": "这周六 20:00 在某某爵士俱乐部",
                        "score": 0.9,
                    },
                    {"title": "缺链接", "content": "should be skipped"},
                ]
            },
        )

    results = _client(handler).search("广州 爵士", max_results=3)

    assert len(results) == 1
    assert results[0].title == "广州爵士周末"
    assert results[0].score == pytest.approx(0.9)


def test_auth_error_has_hint() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text="unauthorized")

    with pytest.raises(WebSearchError) as excinfo:
        _client(handler).search("test")

    assert "AROUNDME_TAVILY_API_KEY" in str(excinfo.value)


def test_rate_limit_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, text="rate limited")

    with pytest.raises(WebSearchError) as excinfo:
        _client(handler).search("test")

    assert "限流" in str(excinfo.value)


def test_missing_results_key() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"answer": "no results"})

    with pytest.raises(WebSearchError):
        _client(handler).search("test")
