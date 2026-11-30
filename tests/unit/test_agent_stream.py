"""流式包装：事件转发、done 事件、异常传播。"""

from __future__ import annotations

import pytest

from app.agent.stream import run_agent_stream
from app.config import Settings


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(_env_file=None, database_path=tmp_path / "stream.db")


def test_stream_forwards_events_and_done(settings: Settings, monkeypatch) -> None:
    captured: dict = {}

    def fake_run_agent(*args, on_event=None, stream=False, **kwargs):
        captured["stream"] = stream
        captured["kwargs"] = kwargs
        on_event({"event": "plan", "plan": ["1. 查活动"]})
        on_event({"event": "delta", "text": "你"})
        return "RESULT"

    monkeypatch.setattr("app.agent.stream.run_agent", fake_run_agent)

    events = list(run_agent_stream(settings, "找活动", memory=["兴趣：爵士"]))

    assert captured["stream"] is True
    assert captured["kwargs"]["memory"] == ["兴趣：爵士"]
    assert events[0]["event"] == "plan"
    assert events[1] == {"event": "delta", "text": "你"}
    assert events[-1] == {"event": "done", "result": "RESULT"}


def test_stream_propagates_worker_error(settings: Settings, monkeypatch) -> None:
    def fake_run_agent(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr("app.agent.stream.run_agent", fake_run_agent)

    with pytest.raises(RuntimeError, match="boom"):
        list(run_agent_stream(settings, "找活动"))
