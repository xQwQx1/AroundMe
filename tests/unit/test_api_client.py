from __future__ import annotations

import json

import httpx
import pytest

from app.ui.api_client import ApiError, fetch_event, fetch_health, search_events


def test_fetch_health_returns_json() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/health"
        return httpx.Response(200, json={"status": "ok"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert fetch_health("http://api.test", client=client) == {"status": "ok"}


def test_fetch_health_raises_on_http_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"detail": "boom"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ApiError):
            fetch_health("http://api.test", client=client)


def test_fetch_health_rejects_non_object_json() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=["not", "an", "object"])

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ApiError):
            fetch_health("http://api.test", client=client)


def test_search_events_posts_query_body() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["method"] = request.method
        captured["path"] = request.url.path
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"count": 0, "items": []})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = search_events(
            "http://api.test",
            radius_km=8,
            interests=["爵士"],
            budget_max_yuan=100,
            days=7,
            limit=3,
            client=client,
        )

    assert result == {"count": 0, "items": []}
    assert captured["method"] == "POST"
    assert captured["path"] == "/search"
    assert captured["body"] == {
        "radius_km": 8,
        "interests": ["爵士"],
        "limit": 3,
        "sort": "distance",
        "budget_max_yuan": 100,
        "days": 7,
    }


def test_search_events_omits_unset_optional_fields() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"count": 0, "items": []})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        search_events("http://api.test", client=client)

    body = captured["body"]
    assert isinstance(body, dict)
    assert "lat" not in body
    assert "budget_max_yuan" not in body
    assert "days" not in body


def test_api_error_includes_response_detail() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            422, json={"detail": "radius_km: 必须在 0.5 到 50 公里之间"}
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ApiError, match="radius_km"):
            search_events("http://api.test", client=client)


def test_api_error_handles_validation_list() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(422, json={"detail": [{"msg": "Field required"}]})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ApiError, match="Field required"):
            search_events("http://api.test", client=client)


def test_fetch_event_encodes_path() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/events/seed-001"
        return httpx.Response(200, json={"id": "seed-001"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert fetch_event("http://api.test", "seed-001", client=client) == {
            "id": "seed-001"
        }
