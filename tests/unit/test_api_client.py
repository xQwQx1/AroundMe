from __future__ import annotations

import httpx
import pytest

from app.ui.api_client import ApiError, fetch_health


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
