"""流式跑一轮 Agent。

同步的 runner 放在工作线程里跑，事件通过队列交给生成器：
这样 Agent 循环本身不用改成 async/生成器，也能一边跑一边把
“计划 → 工具 → 重规划 → 回答增量”推给前端。

代价是多一个线程；收益是同一套 runner 同时支持同步和流式，
不会出现“流式版和普通版逻辑不一致”这种最难查的 bug。
"""

from __future__ import annotations

import queue
import threading
from collections.abc import Iterator, Sequence
from datetime import datetime
from typing import Any

from app.agent.runner import run_agent
from app.config import Settings
from app.domain.geo import GeoPoint


def run_agent_stream(
    settings: Settings,
    question: str,
    *,
    client=None,
    now: datetime | None = None,
    history: Sequence[dict[str, str]] | None = None,
    allow_web: bool = False,
    plan_first: bool = False,
    temperature: float | None = None,
    current_location: GeoPoint | None = None,
    location_label: str | None = None,
    location_text: str | None = None,
    memory: Sequence[str] = (),
    conversation_summary: str | None = None,
) -> Iterator[dict[str, Any]]:
    """逐个产出事件；最后一个事件是 {"event": "done", "result": AgentResult}。

    事件类型：plan / tool / replan / delta。
    """
    events: queue.Queue[dict[str, Any] | None] = queue.Queue()
    box: dict[str, Any] = {}

    def worker() -> None:
        try:
            box["result"] = run_agent(
                settings,
                question,
                client=client,
                now=now,
                history=history,
                allow_web=allow_web,
                plan_first=plan_first,
                temperature=temperature,
                current_location=current_location,
                location_label=location_label,
                location_text=location_text,
                memory=memory,
                conversation_summary=conversation_summary,
                on_event=events.put,
                stream=True,
            )
        except Exception as exc:  # noqa: BLE001 - 交给调用方转成错误事件
            box["error"] = exc
        finally:
            events.put(None)

    thread = threading.Thread(target=worker, name="aroundme-agent-stream", daemon=True)
    thread.start()

    while True:
        item = events.get()
        if item is None:
            break
        yield item

    thread.join(timeout=1.0)

    error = box.get("error")
    if error is not None:
        raise error

    result = box.get("result")
    if result is not None:
        yield {"event": "done", "result": result}
