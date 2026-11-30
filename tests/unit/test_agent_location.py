from __future__ import annotations

from app.agent.runner import _guess_location, _needs_tools


def test_guess_location_extracts_nearby_place() -> None:
    assert _guess_location("我在番禺广场附近想散步") == "番禺广场"
    assert _guess_location("珠江新城附近有什么好吃的") == "珠江新城"


def test_guess_location_extracts_origin() -> None:
    assert _guess_location("从广州塔骑车去天河体育中心") == "广州塔"


def test_guess_location_extracts_home_area() -> None:
    assert _guess_location("我住在番禺，平时喜欢散步") == "番禺"
    assert _guess_location("我家在天河区") == "天河区"


def test_guess_location_returns_none_without_place() -> None:
    assert _guess_location("这周末有什么活动") is None


def test_small_talk_does_not_require_tools() -> None:
    # 这句曾经因为包含“哪里”被当成搜索请求，于是模型去搜了几个活动来回答“我在哪”。
    assert not _needs_tools("你好，知道现在定位是哪里嘛")
    assert not _needs_tools("你是谁")
    assert not _needs_tools("谢谢")


def test_data_questions_still_require_tools() -> None:
    assert _needs_tools("番禺附近有什么好吃的")
    assert _needs_tools("推荐几个周末的演出")
    assert _needs_tools("从广州塔骑车去天河体育中心怎么走")
    # 说偏好时也按“需要数据”处理：不查就答，模型会编出不存在的地点。
    assert _needs_tools("我住在番禺，平时喜欢散步")
