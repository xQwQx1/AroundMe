"""调用 AroundMe API 的小客户端。

把网络请求从页面代码里拆出来，页面只负责展示，客户端可以单独测试。

错误统一包成 ApiError：
- 网络不通、超时；
- 状态码 4xx/5xx；
- 返回体不是合法 JSON。
页面只需要捕获一种异常。
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from typing import Any
from urllib.parse import quote

import httpx


class ApiError(RuntimeError):
    """API 请求失败。"""


def fetch_health(
    base_url: str,
    *,
    timeout: float = 3.0,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    payload = _request_json(
        "GET", _url(base_url, "/health"), timeout=timeout, client=client
    )
    return _expect_object(payload)


def search_events(
    base_url: str,
    *,
    lat: float | None = None,
    lng: float | None = None,
    location_text: str | None = None,
    radius_km: float = 5.0,
    interests: Iterable[str] = (),
    budget_max_yuan: float | None = None,
    days: int | None = None,
    limit: int = 10,
    sort: str = "distance",
    profile_id: str | None = None,
    timeout: float = 8.0,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "radius_km": radius_km,
        "interests": list(interests),
        "limit": limit,
        "sort": sort,
    }
    if location_text:
        body["location_text"] = location_text
    elif lat is not None and lng is not None:
        body["lat"] = lat
        body["lng"] = lng
    if budget_max_yuan is not None:
        body["budget_max_yuan"] = budget_max_yuan
    if days is not None:
        body["days"] = days
    if profile_id:
        body["profile_id"] = profile_id

    payload = _request_json(
        "POST",
        _url(base_url, "/search"),
        payload=body,
        timeout=timeout,
        client=client,
    )
    return _expect_object(payload)


def geocode(
    base_url: str,
    text: str,
    *,
    timeout: float = 8.0,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """地点文本 → 坐标。没有配置地图 key 时 API 返回 503。"""
    payload = _request_json(
        "POST",
        _url(base_url, "/geocode"),
        payload={"text": text},
        timeout=timeout,
        client=client,
    )
    return _expect_object(payload)


def fetch_event(
    base_url: str,
    event_id: str,
    *,
    timeout: float = 5.0,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    payload = _request_json(
        "GET",
        _url(base_url, f"/events/{quote(event_id, safe='')}"),
        timeout=timeout,
        client=client,
    )
    return _expect_object(payload)


def fetch_sources(
    base_url: str,
    *,
    timeout: float = 5.0,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    payload = _request_json(
        "GET", _url(base_url, "/sources"), timeout=timeout, client=client
    )
    return _expect_object(payload)


def search_venues(
    base_url: str,
    *,
    lat: float | None = None,
    lng: float | None = None,
    location_text: str | None = None,
    radius_km: float = 5.0,
    categories: Iterable[str] = (),
    limit: int = 20,
    timeout: float = 20.0,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """找附近场地。没有配地图 key 时，location_text 会解析失败（503）。"""
    payload = _request_json(
        "POST",
        _url(base_url, "/venues/search"),
        payload=_venue_body(
            lat=lat,
            lng=lng,
            location_text=location_text,
            radius_km=radius_km,
            categories=categories,
            limit=limit,
        ),
        timeout=timeout,
        client=client,
    )
    return _expect_object(payload)


def refresh_venues(
    base_url: str,
    *,
    lat: float | None = None,
    lng: float | None = None,
    location_text: str | None = None,
    radius_km: float = 5.0,
    categories: Iterable[str] = (),
    limit: int = 20,
    timeout: float = 60.0,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """在线抓一批场地入库，可能比较慢，超时给得宽一些。"""
    payload = _request_json(
        "POST",
        _url(base_url, "/venues/refresh"),
        payload=_venue_body(
            lat=lat,
            lng=lng,
            location_text=location_text,
            radius_km=radius_km,
            categories=categories,
            limit=limit,
        ),
        timeout=timeout,
        client=client,
    )
    return _expect_object(payload)


def _venue_body(
    *,
    lat: float | None,
    lng: float | None,
    location_text: str | None,
    radius_km: float,
    categories: Iterable[str],
    limit: int,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "radius_km": radius_km,
        "categories": list(categories),
        "limit": limit,
    }
    if location_text:
        body["location_text"] = location_text
    elif lat is not None and lng is not None:
        body["lat"] = lat
        body["lng"] = lng
    return body

def fetch_tags(
    base_url: str,
    *,
    timeout: float = 5.0,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    payload = _request_json(
        "GET", _url(base_url, "/tags"), timeout=timeout, client=client
    )
    return _expect_object(payload)


def extract_event(
    base_url: str,
    text: str,
    *,
    timeout: float = 60.0,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """从粘贴的文本里抽取活动字段。"""
    payload = _request_json(
        "POST",
        _url(base_url, "/extract"),
        payload={"text": text},
        timeout=timeout,
        client=client,
    )
    return _expect_object(payload)


def save_event(
    base_url: str,
    event: dict[str, Any],
    *,
    timeout: float = 10.0,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """把手动确认后的活动写进库。"""
    payload = _request_json(
        "POST",
        _url(base_url, "/events"),
        payload=event,
        timeout=timeout,
        client=client,
    )
    return _expect_object(payload)


def stream_chat(
    base_url: str,
    message: str,
    *,
    session_id: str | None = None,
    allow_web: bool = False,
    lat: float | None = None,
    lng: float | None = None,
    location_label: str | None = None,
    location_text: str | None = None,
    profile_id: str | None = None,
    timeout: float = 180.0,
) -> Iterator[dict[str, Any]]:
    """流式对话：逐条产出事件（start/plan/tool/replan/delta/done/error）。

    直接用 httpx 读 SSE，不依赖浏览器的 EventSource：
    Streamlit 跑在服务端，读流比在页面里拼 JS 简单也更稳。
    """
    body: dict[str, Any] = {
        "message": message,
        "session_id": session_id,
        "allow_web": allow_web,
    }
    if lat is not None and lng is not None:
        body["lat"] = lat
        body["lng"] = lng
    if location_label:
        body["location_label"] = location_label
    if location_text:
        body["location_text"] = location_text
    if profile_id:
        body["profile_id"] = profile_id

    url = _url(base_url, "/chat/stream")
    try:
        with httpx.Client(timeout=timeout) as client:
            with client.stream(
                "POST",
                url,
                json=body,
                headers={"Accept": "text/event-stream"},
            ) as response:
                if response.status_code >= 400:
                    raise ApiError(
                        f"API 返回 {response.status_code}：{_error_detail(response)}"
                    )
                yield from _iter_sse(response)
    except httpx.HTTPError as exc:
        raise ApiError(f"无法访问 {url}：{exc}") from exc


def _iter_sse(response: httpx.Response) -> Iterator[dict[str, Any]]:
    event = "message"
    for raw in response.iter_lines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("event:"):
            event = line[len("event:") :].strip() or "message"
            continue
        if not line.startswith("data:"):
            continue
        data = line[len("data:") :].strip()
        try:
            payload = json.loads(data)
        except ValueError:
            continue
        if isinstance(payload, dict):
            yield {"event": event, **payload}
        else:
            yield {"event": event, "value": payload}


def fetch_chat_history(
    base_url: str,
    session_id: str,
    *,
    timeout: float = 5.0,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """取回会话文本历史（刷新页面后恢复对话用）。"""
    payload = _request_json(
        "GET",
        _url(base_url, f"/chat/{quote(session_id, safe='')}"),
        timeout=timeout,
        client=client,
    )
    return _expect_object(payload)


def fetch_profile(
    base_url: str,
    profile_id: str,
    *,
    timeout: float = 5.0,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    payload = _request_json(
        "GET",
        _url(base_url, f"/profile/{quote(profile_id, safe='')}"),
        timeout=timeout,
        client=client,
    )
    return _expect_object(payload)


def post_feedback(
    base_url: str,
    *,
    profile_id: str,
    event_id: str,
    action: str,
    timeout: float = 5.0,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    payload = _request_json(
        "POST",
        _url(base_url, "/feedback"),
        payload={
            "profile_id": profile_id,
            "event_id": event_id,
            "action": action,
        },
        timeout=timeout,
        client=client,
    )
    return _expect_object(payload)


def _url(base_url: str, path: str) -> str:
    return f"{base_url.rstrip('/')}{path}"


def _request_json(
    method: str,
    url: str,
    *,
    payload: dict[str, Any] | None = None,
    timeout: float,
    client: httpx.Client | None,
) -> Any:
    try:
        if client is not None:
            response = client.request(method, url, json=payload)
        else:
            with httpx.Client(timeout=timeout) as owned_client:
                response = owned_client.request(method, url, json=payload)
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        raise ApiError(
            f"API 返回 {exc.response.status_code}：{_error_detail(exc.response)}"
        ) from exc
    except httpx.HTTPError as exc:
        raise ApiError(f"无法访问 {url}：{exc}") from exc

    try:
        return response.json()
    except ValueError as exc:
        raise ApiError(f"{url} 返回的不是合法 JSON") from exc


def _error_detail(response: httpx.Response) -> str:
    """从 FastAPI 的错误响应里取出人类可读的原因。"""
    try:
        payload = response.json()
    except ValueError:
        return response.text[:200] or "（无响应内容）"

    if isinstance(payload, dict):
        detail = payload.get("detail")
        if isinstance(detail, str):
            return detail
        if isinstance(detail, list):
            # Pydantic 校验失败时 detail 是一个列表。
            messages = [
                str(item.get("msg", item)) if isinstance(item, dict) else str(item)
                for item in detail
            ]
            return "；".join(messages)

    return str(payload)[:200]


def _expect_object(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ApiError(f"API 返回的不是 JSON 对象：{payload!r}")
    return payload
