from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.locate import build_locate_page, safe_return_url
from app.config import get_settings
from app.infra.db.migrate import migrate
from app.main import app


@pytest.fixture
def client(tmp_path: Path, monkeypatch) -> TestClient:
    path = tmp_path / "locate.db"
    migrate(path)
    monkeypatch.setenv("AROUNDME_DATABASE_PATH", str(path))
    get_settings.cache_clear()
    with TestClient(app) as test_client:
        yield test_client
    get_settings.cache_clear()


def test_locate_page_returns_html_with_geolocation(client: TestClient) -> None:
    response = client.get(
        "/locate", params={"return": "http://127.0.0.1:8501/?s=abc"}
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    body = response.text
    assert "navigator.geolocation.getCurrentPosition" in body
    assert "http://127.0.0.1:8501/?s=abc" in body
    assert "lat" in body and "lng" in body


def test_locate_rejects_non_http_return(client: TestClient) -> None:
    response = client.get("/locate", params={"return": "javascript:alert(1)"})
    assert response.status_code == 200
    assert "javascript:" not in response.text


def test_safe_return_url_falls_back_to_default() -> None:
    assert safe_return_url("javascript:alert(1)", "http://127.0.0.1:8501/") == (
        "http://127.0.0.1:8501/"
    )
    assert safe_return_url(None, "http://127.0.0.1:8501/") == (
        "http://127.0.0.1:8501/"
    )
    assert safe_return_url("http://127.0.0.1:8501/x", "http://127.0.0.1:8501/") == (
        "http://127.0.0.1:8501/x"
    )


def test_locate_page_escapes_script_breakout() -> None:
    html = build_locate_page("http://127.0.0.1:8501/</script><script>alert(1)")
    assert "</script><script>alert(1)" not in html
