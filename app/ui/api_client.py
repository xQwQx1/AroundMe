"""调用 AroundMe API 的小客户端。

把网络请求从页面代码里拆出来，页面只负责展示，客户端可以单独测试。

错误统一包成 ApiError：
- 网络不通、超时；
- 状态码 4xx/5xx；
- 返回体不是合法 JSON。
页面只需要捕获一种异常。
"""

from __future__ import annotations

from collections.abc import Iterable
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
    radius_km: float = 5.0,
    interests: Iterable[str] = (),
    budget_max_yuan: float | None = None,
    days: int | None = None,
    limit: int = 10,
    profile_id: str | None = None,
    timeout: float = 8.0,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "radius_km": radius_km,
        "interests": list(interests),
        "limit": limit,
    }
    if lat is not None and lng is not None:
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


def parse_query(
    base_url: str,
    text: str,
    *,
    timeout: float = 30.0,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """把一句话解析成搜索条件。LLM 慢，所以超时给得比普通接口长。"""
    payload = _request_json(
        "POST",
        _url(base_url, "/parse"),
        payload={"text": text},
        timeout=timeout,
        client=client,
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


def run_agent(
    base_url: str,
    question: str,
    *,
    timeout: float = 90.0,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Agent 模式：可能走多轮工具调用，超时给得更宽。"""
    payload = _request_json(
        "POST",
        _url(base_url, "/agent"),
        payload={"question": question},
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
