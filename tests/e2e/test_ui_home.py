"""UI 冒烟测试：用 Streamlit 的 AppTest 真跑一遍页面脚本。

这些测试不打真实网络：所有 api_client 调用都被替换成假数据。
价值在于抓“控件状态被重复覆盖”“widget state 改晚了”这类只在运行时才炸的问题
（比如选过区域之后粘贴坐标不生效）。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from streamlit.testing.v1 import AppTest

SCRIPT = Path(__file__).resolve().parents[2] / "streamlit_app.py"


def _patch(monkeypatch: pytest.MonkeyPatch) -> None:
    # 地图组件会把 Leaflet 的 JS/CSS 内联进 iframe（约 1MB），
    # 在 AppTest 里序列化一次要好几秒；这里只测页面逻辑，不测瓦片。
    monkeypatch.setattr("app.ui.Home.render_map", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        "app.ui.Home.fetch_health",
        lambda *args, **kwargs: {
            "status": "ok",
            "event_count": 3,
            "venue_count": 2,
        },
    )
    monkeypatch.setattr(
        "app.ui.Home.fetch_tags",
        lambda *args, **kwargs: {"items": [{"tag": "音乐"}]},
    )
    monkeypatch.setattr(
        "app.ui.Home.fetch_profile",
        lambda *args, **kwargs: {"interests": {}},
    )
    monkeypatch.setattr(
        "app.ui.Home.fetch_chat_history",
        lambda *args, **kwargs: {"messages": []},
    )
    # “更多功能”里的场地查询在首次渲染时就会跑，别让它打真接口。
    monkeypatch.setattr(
        "app.ui.Home.search_venues",
        lambda *args, **kwargs: {"items": [], "count": 0},
    )
    monkeypatch.setattr(
        "app.ui.Home.refresh_venues",
        lambda *args, **kwargs: {"items": [], "count": 0, "fetched": 0},
    )


def _captions(at: AppTest) -> str:
    return "\n".join(item.value for item in at.sidebar.caption)


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch) -> AppTest:
    _patch(monkeypatch)
    at = AppTest.from_file(SCRIPT, default_timeout=60)
    at.run()
    return at


def test_home_runs_without_exception(app: AppTest) -> None:
    assert not app.exception
    assert app.sidebar.selectbox  # 区域选择存在


def test_district_selection_moves_center(app: AppTest) -> None:
    app.sidebar.selectbox[0].select("番禺区").run()
    assert not app.exception
    assert "番禺区" in _captions(app)


def test_manual_coords_override_district(app: AppTest) -> None:
    # 先选区域，再粘坐标：粘贴的坐标必须生效（这正是之前失效的地方）。
    app.sidebar.selectbox[0].select("天河区").run()
    assert "天河区" in _captions(app)

    app.sidebar.text_input(key="geo_text").set_value("22.9380,113.3840").run()
    assert not app.exception
    captions = _captions(app)
    assert "手填坐标" in captions
    assert "22.9380" in captions


def test_district_change_overrides_manual_coords(app: AppTest) -> None:
    app.sidebar.text_input(key="geo_text").set_value("22.9380,113.3840").run()
    assert "手填坐标" in _captions(app)

    app.sidebar.selectbox[0].select("海珠区").run()
    assert not app.exception
    assert "海珠区" in _captions(app)


def test_chat_uses_current_location(
    app: AppTest, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: dict = {}

    def fake_stream_chat(base_url, message, **kwargs):
        sent["message"] = message
        sent.update(kwargs)
        yield {"event": "delta", "text": "你现在在番禺区。"}
        yield {
            "event": "done",
            "session_id": "sess-1",
            "answer": "你现在在番禺区。",
            "items": [],
            "places": [],
            "plan": [],
            "trace": [],
        }

    monkeypatch.setattr("app.ui.Home.stream_chat", fake_stream_chat)

    app.sidebar.selectbox[0].select("番禺区").run()
    app.chat_input[0].set_value("你好，知道现在定位是哪里嘛").run()

    assert not app.exception
    assert sent["message"] == "你好，知道现在定位是哪里嘛"
    assert sent["location_label"] == "番禺区"
    assert sent["lat"] == pytest.approx(22.938)
    assert sent["lng"] == pytest.approx(113.384)
    assert sent["profile_id"] == "demo-user"
    stored = app.session_state["chat_messages"][-1]
    assert stored["content"] == "你现在在番禺区。"


def test_chat_without_location_sends_none(
    app: AppTest, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: dict = {}

    def fake_stream_chat(base_url, message, **kwargs):
        sent.update(kwargs)
        yield {"event": "delta", "text": "还没定位。"}
        yield {
            "event": "done",
            "session_id": "sess-2",
            "answer": "还没定位。",
            "items": [],
            "places": [],
            "plan": [],
            "trace": [],
        }

    monkeypatch.setattr("app.ui.Home.stream_chat", fake_stream_chat)
    app.chat_input[0].set_value("我在哪").run()

    assert not app.exception
    assert sent["lat"] is None
    assert sent["lng"] is None
    assert sent["location_label"] is None
    assert sent["location_text"] is None


def test_chat_forwards_typed_place(
    app: AppTest, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: dict = {}

    def fake_stream_chat(base_url, message, **kwargs):
        sent.update(kwargs)
        yield {"event": "delta", "text": "好。"}
        yield {
            "event": "done",
            "session_id": "sess-3",
            "answer": "好。",
            "items": [],
            "places": [],
            "plan": [],
            "trace": [],
        }

    monkeypatch.setattr("app.ui.Home.stream_chat", fake_stream_chat)
    app.sidebar.text_input(key="location_text").set_value("番禺广场").run()
    app.chat_input[0].set_value("附近有什么好吃的").run()

    assert not app.exception
    assert sent["location_text"] == "番禺广场"
    assert sent["lat"] is None


def test_chat_shows_replan_details(
    app: AppTest, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake_stream_chat(base_url, message, **kwargs):
        yield {"event": "delta", "text": "放大半径后找到了。"}
        yield {
            "event": "replan",
            "round": 1,
            "problems": ["活动搜索 0 条"],
            "hint": "把半径放大到 10 公里",
            "plan": ["radius_km=10"],
        }
        yield {
            "event": "done",
            "session_id": "sess-4",
            "answer": "放大半径后找到了。",
            "items": [],
            "places": [],
            "plan": [],
            "replans": [
                {
                    "round": 1,
                    "problems": ["活动搜索 0 条"],
                    "hint": "把半径放大到 10 公里",
                    "plan": ["radius_km=10"],
                }
            ],
            "trace": [],
        }

    monkeypatch.setattr("app.ui.Home.stream_chat", fake_stream_chat)
    app.chat_input[0].set_value("附近有什么活动").run()

    assert not app.exception
    labels = [item.label for item in app.expander]
    assert any("重规划" in label for label in labels)
    stored = app.session_state["chat_messages"][-1]
    assert stored["replans"][0]["hint"] == "把半径放大到 10 公里"


def test_chat_stream_error_is_shown(
    app: AppTest, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake_stream_chat(base_url, message, **kwargs):
        yield {"event": "delta", "text": "半句"}
        yield {"event": "error", "message": "模型限流"}

    monkeypatch.setattr("app.ui.Home.stream_chat", fake_stream_chat)
    app.chat_input[0].set_value("附近有什么活动").run()

    assert not app.exception
    stored = app.session_state["chat_messages"][-1]
    assert stored["role"] == "assistant"
    assert "模型限流" in stored["content"]


def test_chat_turn_is_not_duplicated(
    app: AppTest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """一次提问只应产生一问一答；以前会先渲染再 rerun，看起来像回答重复了。"""

    def fake_stream_chat(base_url, message, **kwargs):
        yield {"event": "delta", "text": "你"}
        yield {"event": "delta", "text": "好"}
        yield {
            "event": "done",
            "session_id": "sess-dup",
            "answer": "你好",
            "items": [],
            "places": [],
            "plan": [],
            "trace": [],
        }

    reruns: list[int] = []
    monkeypatch.setattr("streamlit.rerun", lambda *a, **k: reruns.append(1))
    monkeypatch.setattr("app.ui.Home.stream_chat", fake_stream_chat)

    app.chat_input[0].set_value("你好").run()

    messages = app.session_state["chat_messages"]
    assert [message["role"] for message in messages] == ["user", "assistant"]
    assert messages[-1]["content"] == "你好"
    assert reruns == []  # 不再靠 rerun 重画，避免“回答出现两次”
