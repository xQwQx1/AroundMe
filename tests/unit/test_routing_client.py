from __future__ import annotations

import httpx
import pytest

from app.application.errors import RouteError
from app.domain.geo import GeoPoint
from app.infra.routing import TencentRouteClient


def _client(handler) -> TencentRouteClient:
    return TencentRouteClient(
        "test-key", client=httpx.Client(transport=httpx.MockTransport(handler))
    )


def test_route_parses_distance_and_steps() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["params"] = dict(request.url.params)
        captured["path"] = request.url.path
        return httpx.Response(
            200,
            json={
                "status": 0,
                "result": {
                    "routes": [
                        {
                            "distance": 2400,
                            "duration": 1800,
                            "steps": [
                                {
                                    "instruction": "向东步行 200 米",
                                    "distance": 200,
                                    "duration": 150,
                                }
                            ],
                        }
                    ]
                },
            },
        )

    result = _client(handler).route(
        GeoPoint(22.938, 113.384), GeoPoint(23.106, 113.324), mode="walking"
    )

    assert result.distance_km == pytest.approx(2.4)
    assert result.duration_min == pytest.approx(30.0)
    assert result.steps[0].instruction.startswith("向东")
    assert "/walking/" in str(captured["path"])
    # 请求里的坐标是 GCJ-02，应该和输入 WGS-84 不同。
    assert captured["params"]["from"] != "22.938,113.384"


def test_route_error_has_hint() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"status": 121, "message": "此key每日调用量已达到上限"}
        )

    with pytest.raises(RouteError) as excinfo:
        _client(handler).route(GeoPoint(23.1, 113.3), GeoPoint(23.2, 113.4))

    assert "额度" in str(excinfo.value)


def test_route_rejects_unknown_mode() -> None:
    with pytest.raises(RouteError):
        _client(lambda request: httpx.Response(200, json={})).route(
            GeoPoint(23.1, 113.3), GeoPoint(23.2, 113.4), mode="teleport"
        )
