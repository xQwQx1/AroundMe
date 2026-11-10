"""调用 AroundMe API 的小客户端。

把网络请求从页面代码里拆出来，页面只负责展示，客户端可以单独测试。
"""

from __future__ import annotations

from typing import Any

import httpx


class ApiError(RuntimeError):
    """API 请求失败。"""


def fetch_health(
    base_url: str,
    *,
    timeout: float = 3.0,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    url = f"{base_url.rstrip('/')}/health"

    try:
        if client is not None:
            response = client.get(url)
        else:
            with httpx.Client(timeout=timeout) as owned_client:
                response = owned_client.get(url)
        response.raise_for_status()
        payload = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise ApiError(f"无法读取 {url}：{exc}") from exc

    if not isinstance(payload, dict):
        raise ApiError(f"API 返回的不是 JSON 对象：{payload!r}")

    return payload
