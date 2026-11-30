from __future__ import annotations

from pathlib import Path

import pytest

from app.application.errors import RouteUnavailableError
from app.application.routing import plan_route
from app.config import GUANGZHOU
from app.domain.geo import GeoPoint
from app.infra.routing import RouteResult, RouteStep


class FakeClient:
    def __init__(self) -> None:
        self.calls: list[tuple[GeoPoint, GeoPoint, str]] = []

    def route(self, origin: GeoPoint, destination: GeoPoint, *, mode: str):
        self.calls.append((origin, destination, mode))
        return RouteResult(
            mode=mode,
            distance_km=3.2,
            duration_min=42.0,
            steps=(RouteStep("沿江边绿道向东", 1200, 900),),
        )


def test_plan_route_uses_points_and_client(tmp_path: Path) -> None:
    client = FakeClient()

    plan = plan_route(
        tmp_path / "route.db",
        GUANGZHOU,
        client=client,  # type: ignore[arg-type]
        origin=GeoPoint(22.938, 113.384),
        destination=GeoPoint(23.106, 113.324),
        mode="bicycling",
    )

    assert plan.distance_km == 3.2
    assert plan.duration_min == 42.0
    assert plan.mode == "bicycling"
    assert plan.steps[0].instruction.startswith("沿江")
    assert client.calls[0][2] == "bicycling"


def test_plan_route_requires_key(tmp_path: Path) -> None:
    with pytest.raises(RouteUnavailableError):
        plan_route(
            tmp_path / "route.db",
            GUANGZHOU,
            client=None,
            origin=GeoPoint(22.938, 113.384),
            destination=GeoPoint(23.106, 113.324),
        )
