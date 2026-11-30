"""Tavily 联网检索适配器。

只做“搜索”，不抓页面：拿标题、摘要、链接，正文由后续 LLM 抽取。
好处是不用绕登录/反爬，也不会把别人的页面整篇复制进库。

接口：POST https://api.tavily.com/search
文档：https://docs.tavily.com/
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

from app.application.errors import WebSearchError
from app.config import Settings


@dataclass(frozen=True)
class WebResult:
    """一条搜索结果。content 是搜索服务给的摘要，不是整页正文。"""

    title: str
    url: str
    content: str
    score: float = 0.0


@dataclass(frozen=True)
class TavilyClient:
    api_key: str
    base_url: str = "https://api.tavily.com"
    timeout: float = 20.0
    client: httpx.Client | None = None

    def __post_init__(self) -> None:
        if not self.api_key.strip():
            raise ValueError("Tavily key 不能为空")

    def search(
        self,
        query: str,
        *,
        max_results: int = 5,
        search_depth: str = "basic",
    ) -> list[WebResult]:
        payload: dict[str, Any] = {
            "api_key": self.api_key,
            "query": query,
            "search_depth": search_depth,
            "max_results": max(1, min(max_results, 10)),
            "include_answer": False,
            "include_raw_content": False,
        }
        data = self._post(payload)
        results = data.get("results")
        if not isinstance(results, list):
            raise WebSearchError("Tavily 返回里没有 results")

        parsed: list[WebResult] = []
        for item in results:
            if not isinstance(item, dict):
                continue
            url = str(item.get("url") or "").strip()
            title = str(item.get("title") or "").strip()
            content = str(item.get("content") or "").strip()
            if not url or not title:
                continue
            parsed.append(
                WebResult(
                    title=title,
                    url=url,
                    content=content,
                    score=float(item.get("score") or 0.0),
                )
            )
        return parsed

    def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        url = f"{self.base_url.rstrip('/')}/search"
        try:
            if self.client is not None:
                response = self.client.post(url, json=payload)
            else:
                with httpx.Client(timeout=self.timeout) as owned:
                    response = owned.post(url, json=payload)
        except httpx.HTTPError as exc:
            raise WebSearchError(f"请求 Tavily 失败：{exc}") from exc

        if response.status_code in (401, 403):
            raise WebSearchError(
                "Tavily 鉴权失败：检查 AROUNDME_TAVILY_API_KEY 是否正确"
            )
        if response.status_code == 429:
            raise WebSearchError("Tavily 限流或额度用完，稍后再试")
        if response.status_code != 200:
            raise WebSearchError(
                f"Tavily 返回 {response.status_code}：{response.text[:160]}"
            )

        try:
            data = response.json()
        except ValueError as exc:
            raise WebSearchError("Tavily 返回的不是 JSON") from exc
        if not isinstance(data, dict):
            raise WebSearchError("Tavily 返回格式不对")
        return data


def web_search_from_settings(settings: Settings) -> TavilyClient | None:
    if settings.tavily_api_key is None:
        return None
    return TavilyClient(
        settings.tavily_api_key,
        base_url=settings.tavily_base_url,
        timeout=settings.tavily_timeout_seconds,
    )
