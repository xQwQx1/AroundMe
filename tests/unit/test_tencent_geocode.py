from __future__ import annotations

import httpx
import pytest

from app.application.errors import GeocodingError, LocationNotFoundError
from app.config import Settings
from app.domain.geo import haversine_km
from app.infra.geocoding import TencentGeocoder, geocoder_from_settings

SUCCESS_PAYLOAD = {
    "status": 0,
    "message": "query ok",
    "result": {
        "title": "珠江新城",
        "location": {"lat": 23.119_1, "lng": 113.321_5},
        "ad_info": {"province": "广东省", "city": "广州市", "district": "天河区"},
        "reliability": 7,
        "level": 8,
    },
}


def _client(payload: dict) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        params = request.url.params
        assert params["address"] == "珠江新城"
        assert params["key"] == "test-key"
        assert params["output"] == "json"
        return httpx.Response(200, json=payload)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_geocode_parses_result_and_converts_coordinates() -> None:
    with _client(SUCCESS_PAYLOAD) as client:
        hit = TencentGeocoder("test-key", client=client).geocode(
            "珠江新城", city="广州"
        )

    assert hit.formatted_address == "珠江新城"
    assert hit.district == "天河区"
    assert hit.city == "广州市"
    assert hit.reliability == 7

    raw = _raw_point(SUCCESS_PAYLOAD)
    # 转换后仍在附近，但不再是 GCJ-02 原值。
    assert haversine_km(raw, hit.point) < 1.0
    assert (hit.point.lat, hit.point.lng) != (raw.lat, raw.lng)


def test_region_is_not_sent_to_avoid_city_center_match() -> None:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(dict(request.url.params))
        return httpx.Response(200, json=SUCCESS_PAYLOAD)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with client:
        TencentGeocoder("test-key", client=client).geocode(
            "珠江新城", city="广州"
        )

    # region/region_fix 会把“广州塔”这类地标模糊匹配成“广州市”，所以不发。
    assert "region" not in captured
    assert "region_fix" not in captured


def test_bad_key_status_raises_geocoding_error() -> None:
    payload = {"status": 311, "message": "key格式错误"}
    with _client(payload) as client:
        with pytest.raises(GeocodingError, match="key"):
            TencentGeocoder("test-key", client=client).geocode("珠江新城")


def test_no_result_status_raises_not_found() -> None:
    payload = {"status": 347, "message": "无结果"}
    with _client(payload) as client:
        with pytest.raises(LocationNotFoundError, match="没有找到"):
            TencentGeocoder("test-key", client=client).geocode("珠江新城")


def test_domain_whitelist_error_mentions_whitelist() -> None:
    payload = {"status": 110, "message": "请求来源未被授权"}
    with _client(payload) as client:
        with pytest.raises(GeocodingError, match="域名白名单"):
            TencentGeocoder("test-key", client=client).geocode("珠江新城")


def test_ip_authorization_error_mentions_ip() -> None:
    payload = {"status": 112, "message": "IP未被授权"}
    with _client(payload) as client:
        with pytest.raises(GeocodingError, match="授权IP"):
            TencentGeocoder("test-key", client=client).geocode("珠江新城")


def test_daily_quota_error_is_reported_as_quota_not_not_found() -> None:
    payload = {"status": 121, "message": "此key每日调用量已达到上限"}
    with _client(payload) as client:
        with pytest.raises(GeocodingError, match="额度不足"):
            TencentGeocoder("test-key", client=client).geocode("珠江新城")


def test_rate_limit_error_is_reported_as_quota() -> None:
    payload = {"status": 120, "message": "此key每秒请求量已达到上限"}
    with _client(payload) as client:
        with pytest.raises(GeocodingError, match="额度不足"):
            TencentGeocoder("test-key", client=client).geocode("珠江新城")


def _sequence_client(payloads: list[dict]):
    queue = list(payloads)
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(dict(request.url.params))
        return httpx.Response(200, json=queue.pop(0))

    return httpx.Client(transport=httpx.MockTransport(handler)), calls


def test_short_address_is_retried_with_city(monkeypatch) -> None:
    client, calls = _sequence_client(
        [
            {"status": 348, "message": "参数错误"},
            SUCCESS_PAYLOAD,
        ]
    )

    with client:
        hit = TencentGeocoder("test-key", client=client).geocode(
            "珠江新城", city="广州"
        )

    assert hit.district == "天河区"
    assert [call["address"] for call in calls] == ["珠江新城", "广州市珠江新城"]


def test_short_address_without_city_is_not_retried() -> None:
    client, calls = _sequence_client([{"status": 348, "message": "参数错误"}])

    with client:
        with pytest.raises(LocationNotFoundError, match="更具体"):
            TencentGeocoder("test-key", client=client).geocode("珠江新城")

    assert len(calls) == 1


def test_address_with_city_prefix_is_not_retried() -> None:
    client, calls = _sequence_client([SUCCESS_PAYLOAD])

    with client:
        TencentGeocoder("test-key", client=client).geocode(
            "广州珠江新城", city="广州"
        )

    assert len(calls) == 1


def test_no_result_after_city_retry_suggests_full_address() -> None:
    client, calls = _sequence_client(
        [
            {"status": 347, "message": "无结果"},
            {"status": 347, "message": "无结果"},
        ]
    )

    with client:
        with pytest.raises(LocationNotFoundError, match="天河区"):
            TencentGeocoder("test-key", client=client).geocode(
                "珠江新城", city="广州"
            )

    assert len(calls) == 2


def test_missing_location_in_result_is_an_error() -> None:
    payload = {"status": 0, "message": "ok", "result": {"title": "x"}}
    with _client(payload) as client:
        with pytest.raises(GeocodingError, match="location"):
            TencentGeocoder("test-key", client=client).geocode("珠江新城")


def test_empty_key_is_rejected() -> None:
    with pytest.raises(ValueError):
        TencentGeocoder("   ")


def test_geocoder_from_settings_requires_key() -> None:
    assert geocoder_from_settings(Settings(_env_file=None)) is None

    settings = Settings(_env_file=None, tencent_map_key="abc")
    geocoder = geocoder_from_settings(settings)
    assert isinstance(geocoder, TencentGeocoder)
    assert geocoder.key == "abc"


def _raw_point(payload: dict):
    from app.domain.geo import GeoPoint

    location = payload["result"]["location"]
    return GeoPoint(float(location["lat"]), float(location["lng"]))
