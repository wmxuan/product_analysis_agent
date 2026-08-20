"""搜索适配器（duckduckgo 主 / Serper 备，同接口可切换）。

- DuckDuckGoAdapter：duckduckgo_search 库（同步 DDGS，asyncio.to_thread 包装）。
- SerperAdapter：httpx POST google.serper.dev/search，可注入 client 便于测试。
- 结果去广告/去重 URL；snippet 截断 200 字。
- 错误码：rate_limit|timeout|network|api。
"""

from __future__ import annotations

import asyncio
from typing import Protocol

import httpx

from app.models import SearchResult

from .config import Settings


class SearchError(Exception):
    def __init__(self, message: str, error_code: str = "search") -> None:
        super().__init__(message)
        self.error_code = error_code  # rate_limit|timeout|network|api


class SearchAdapter(Protocol):
    async def search(self, query: str, max_results: int = 10) -> list[SearchResult]: ...


def _dedupe(results: list[SearchResult]) -> list[SearchResult]:
    """去重 URL（保留首个）。"""
    seen: set[str] = set()
    out: list[SearchResult] = []
    for r in results:
        if not r.url or r.url in seen:
            continue
        seen.add(r.url)
        out.append(SearchResult(title=r.title, url=r.url, snippet=r.snippet[:200]))
    return out


class DuckDuckGoAdapter:
    """duckduckgo_search 库适配器（无 Key）。"""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings

    async def search(self, query: str, max_results: int = 10) -> list[SearchResult]:
        from duckduckgo_search import DDGS

        def _do() -> list[dict]:
            ddgs = DDGS()
            return ddgs.text(query, max_results=max_results) or []

        try:
            raw = await asyncio.to_thread(_do)
        except Exception as e:
            raise SearchError(str(e), "network") from e
        out = []
        for r in raw:
            url = r.get("href") or r.get("url") or ""
            if not url:
                continue
            out.append(
                SearchResult(
                    title=r.get("title", "") or "",
                    url=url,
                    snippet=(r.get("body", "") or "")[:200],
                )
            )
        return _dedupe(out)


class SerperAdapter:
    """Serper（Google）适配器，httpx 实现，可注入 client 便于测试。"""

    URL = "https://google.serper.dev/search"

    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None) -> None:
        self.settings = settings
        self._client = client
        self._own = client is None

    async def search(self, query: str, max_results: int = 10) -> list[SearchResult]:
        client = self._client or httpx.AsyncClient(timeout=10.0)
        try:
            for attempt in range(2):
                try:
                    resp = await client.post(
                        self.URL,
                        json={"q": query, "num": max_results},
                        headers={"X-API-KEY": self.settings.SERPER_API_KEY},
                    )
                except httpx.TimeoutException as e:
                    raise SearchError(str(e), "timeout") from e
                except httpx.HTTPError as e:
                    raise SearchError(str(e), "network") from e
                if resp.status_code == 429:
                    if attempt < 1:
                        await asyncio.sleep(1)
                        continue
                    raise SearchError("rate limit (429)", "rate_limit")
                if resp.status_code >= 400:
                    raise SearchError(f"status {resp.status_code}", "api")
                data = resp.json()
                out = []
                for r in data.get("organic", []):
                    out.append(
                        SearchResult(
                            title=r.get("title", "") or "",
                            url=r.get("link", "") or "",
                            snippet=(r.get("snippet", "") or "")[:200],
                        )
                    )
                return _dedupe(out)
        finally:
            if self._own:
                await client.aclose()
        return []  # 不可达


def get_search_adapter(settings: Settings) -> SearchAdapter:
    """按配置返回适配器；mock 模式返回 MockSearchAdapter。"""
    if settings.is_mock():
        from .mock import MockSearchAdapter

        return MockSearchAdapter()
    if settings.SEARCH_PROVIDER == "serper":
        return SerperAdapter(settings)
    return DuckDuckGoAdapter(settings)
