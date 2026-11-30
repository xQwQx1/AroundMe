from __future__ import annotations

import httpx
import pytest

from app.application.errors import VenueSearchError
from app.domain.geo import GeoPoint
from app.infra.places import TencentPlaceClient

RESPONSE = {
    "status": 0,
    "message": "Success",
    "count": 1,
    "data": [
        {
            "id": "4250602827347645728",
            "title": "越秀公园",
            "address": "广东省广州市越秀区解放北路988号",
            "tel": "020-86661950;020-86662357",
            "category": "旅游景点:国家级景点",
            "location": {"lat": 23.140152, "lng": 113.265621},
            "ad_info": {"district": "越秀区", "city": "广州市"},
        }
    ],
}


def _client(payload: dict, captured: list[dict]) -> TencentPlaceClient:
    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(dict(request.url.params))
        return httpx.Response(200, json=payload)

    return TencentPlaceClient(
        "test-key", client=httpx.Client(transport=httpx.MockTransport(handler))
    )


def test_search_converts_gcj02_to_wgs84() -> None:
    captured: list[dict] = []
    client = _client(RESPONSE, captured)

    hits = client.search("公园", center=GeoPoint(23.1291, 113.2644), radius_km=5)

    assert len(hits) == 1
    hit = hits[0]
    assert hit.name == "越秀公园"
    assert hit.external_id == "4250602827347645728"
    assert hit.district == "越秀区"
    assert abs(hit.point.lat - 23.140152) < 0.01
    assert abs(hit.point.lng - 113.265621) < 0.01
    # 圆心也要按 GCJ-02 传：腾讯的 nearby 边界不认 WGS-84。
    assert captured[0]["boundary"].startswith("nearby(")
    assert "5000" in captured[0]["boundary"]
    assert captured[0]["key"] == "test-key"


def test_search_without_center_uses_region() -> None:
    captured: list[dict] = []
    client = _client(RESPONSE, captured)

    client.search("动物园")

    assert captured[0]["boundary"] == "region(广州,0)"


def test_quota_error_has_actionable_hint() -> None:
    captured: list[dict] = []
    client = _client({"status": 121, "message": "此key每日调用量已达到上限"}, captured)

    with pytest.raises(VenueSearchError) as excinfo:
        client.search("电影院")

    assert "额度" in str(excinfo.value)
    assert "配额管理" in str(excinfo.value)


def test_empty_data_returns_empty_list() -> None:
    captured: list[dict] = []
    client = _client({"status": 0, "data": []}, captured)

    assert client.search("公园") == []
