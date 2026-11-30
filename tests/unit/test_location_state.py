from __future__ import annotations

import pytest

from app.ui.location_state import parse_coords, pick_center, pick_map_center

CITY = (23.1291, 113.2644)


def test_pick_center_prefers_current_location() -> None:
    label, lat, lng = pick_center(
        (22.938, 113.384),
        "番禺区",
        [{"center_lat": 23.1291, "center_lng": 113.2644}],
        city_center=CITY,
    )
    assert (label, lat, lng) == ("番禺区", pytest.approx(22.938), pytest.approx(113.384))


def test_pick_center_falls_back_to_last_search_then_city() -> None:
    label, lat, lng = pick_center(
        None,
        None,
        [None, {"center_lat": 23.1, "center_lng": 113.3, "location_label": "珠江新城"}],
        city_center=CITY,
    )
    assert (label, lat, lng) == ("珠江新城", pytest.approx(23.1), pytest.approx(113.3))

    label, lat, lng = pick_center(None, None, [None, {}], city_center=CITY)
    assert (label, lat, lng) == ("城市中心", pytest.approx(CITY[0]), pytest.approx(CITY[1]))


def test_pick_center_skips_payload_without_coordinates() -> None:
    label, _, _ = pick_center(
        None,
        None,
        [{"count": 3}, {"center_lat": 22.8, "center_lng": 113.5, "location_label": "南沙"}],
        city_center=CITY,
    )
    assert label == "南沙"


def test_parse_coords_accepts_both_commas() -> None:
    assert parse_coords("22.9380,113.3840") == pytest.approx((22.938, 113.384))
    assert parse_coords("22.9380，113.3840") == pytest.approx((22.938, 113.384))


@pytest.mark.parametrize("text", ["", "abc", "22.9", "1,2,3", "91,113", "22.9,181"])
def test_parse_coords_rejects_bad_input(text: str) -> None:
    assert parse_coords(text) is None


def test_pick_map_center_follows_typed_place() -> None:
    """手填地点时，地图要跟着服务端解析出的圆心，而不是区域中心。"""
    label, lat, lng = pick_map_center(
        (22.938, 113.384),
        "番禺区",
        [{"center_lat": 23.1065, "center_lng": 113.3245, "location_label": "珠江新城"}],
        location_text="珠江新城",
        city_center=CITY,
    )
    assert (label, lat, lng) == ("珠江新城", pytest.approx(23.1065), pytest.approx(113.3245))


def test_pick_map_center_without_typed_place_uses_geo() -> None:
    label, lat, lng = pick_map_center(
        (22.938, 113.384),
        "番禺区",
        [{"center_lat": 23.1065, "center_lng": 113.3245}],
        city_center=CITY,
    )
    assert (label, lat, lng) == ("番禺区", pytest.approx(22.938), pytest.approx(113.384))


def test_pick_map_center_typed_place_before_any_search() -> None:
    label, lat, lng = pick_map_center(
        (22.938, 113.384),
        "番禺区",
        [],
        location_text="珠江新城",
        city_center=CITY,
    )
    assert (label, lat, lng) == ("番禺区", pytest.approx(22.938), pytest.approx(113.384))
