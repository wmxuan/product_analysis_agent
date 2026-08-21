"""搜索适配器（duckduckgo 主 / Serper 备，同接口可切换）。

策略（真实搜索，非 mock）：
  - SEARCH_PROVIDER=duckduckgo（默认，免费）：
      ① 先尝试 duckduckgo-search / ddgs 库（优先最新 `ddgs`，兼容旧 `duckduckgo_search`）
      ② 若库失败（TLS/UA/返回 None）→ 回退 httpx 直连 bing.com/search
         （HTTP/1.1 + UA 伪装，禁用 HTTP/2，避免 "SelectedUnofferedKxGroup" 握手错）
         解析方案：bs4 取 li.b_algo
    两层任一成功即返回结果；两层都失败以"第一层原始异常"作为 SearchError。
  - SEARCH_PROVIDER=serper：httpx POST google.serper.dev/search，429 限流重试。

- 结果去广告/去重 URL；snippet 截断 200 字。
- 错误码：rate_limit|timeout|network|api。
"""

from __future__ import annotations

import asyncio
from typing import Protocol

import httpx
from bs4 import BeautifulSoup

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


# ===== Bing 直连回退（解决本地 macOS TLS 握手 SelectedUnofferedKxGroup）=====

_BING_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/127.0.0.0 Safari/537.36"
)


async def _fallback_bing_search(query: str, max_results: int) -> list[SearchResult] | None:
    """httpx 直 Bing（HTTP/1.1，禁用 h2）→ bs4 解析；失败返回 None（不吞）。"""
    try:
        async with httpx.AsyncClient(
            timeout=15.0,
            headers={"User-Agent": _BING_UA, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"},
            follow_redirects=True,
            http2=False,
        ) as c:
            r = await c.get(
                "https://www.bing.com/search",
                params={"q": query, "count": str(max_results)},
            )
    except httpx.HTTPError:
        return None
    if r.status_code != 200:
        return None
    out: list[SearchResult] = []
    soup = BeautifulSoup(r.text, "html.parser")
    for li in soup.select("li.b_algo"):
        if len(out) >= max_results:
            break
        a = li.find("a")
        if not a or not a.get("href"):
            continue
        h2 = li.find("h2")
        caption = li.select_one(".b_caption p")
        out.append(
            SearchResult(
                title=(h2.get_text(strip=True) if h2 else "")[:200],
                url=a["href"],
                snippet=((caption.get_text(strip=True) if caption else "") or "")[:200],
            )
        )
    return out or None  # 解析出 0 条也当失败（让上层保留原始异常）


class DuckDuckGoAdapter:
    """duckduckgo-search / ddgs 库适配器（失败回退 httpx 直 Bing）。"""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings

    @staticmethod
    def _import_ddgs():
        """按可用度导入：新包 ddgs → 旧包 duckduckgo_search；均不可返回 (None, None)。"""
        try:
            from ddgs import DDGS  # type: ignore

            return DDGS, "ddgs"
        except Exception:  # noqa: BLE001
            pass
        try:
            from duckduckgo_search import DDGS  # type: ignore

            return DDGS, "duckduckgo_search"
        except Exception:  # noqa: BLE001
            return None, None

    async def search(self, query: str, max_results: int = 10) -> list[SearchResult]:
        DDGS, _mod = self._import_ddgs()
        first_error: Exception | None = None

        if DDGS is not None:
            def _do() -> list[dict]:
                with DDGS() as ddgs:  # 上下文管理器：避免会话残留 TLS
                    return list(ddgs.text(query, max_results=max_results) or [])

            try:
                raw = await asyncio.to_thread(_do)
            except Exception as e:  # noqa: BLE001
                first_error = e
                raw = None
            # 某些版本返回 None / content=None → 视为失败触发 fallback
            if not raw and first_error is None:
                first_error = SearchError(
                    f"duckduckgo-search returned empty for query={query!r}", "network"
                )
            if raw:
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
                deduped = _dedupe(out)
                if deduped:
                    return deduped

        # ===== 回退：httpx 直 Bing =====
        fb = await _fallback_bing_search(query, max_results)
        if fb:
            return _dedupe(fb)

        # 两层都失败：抛出原始 SearchError
        if isinstance(first_error, SearchError):
            raise first_error
        if first_error:
            msg = (
                f"search failed for {query!r}: "
                f"{type(first_error).__name__}: {first_error}"
            )
        else:
            msg = f"search failed for {query!r}: no adapter available"
        raise SearchError(msg, "network") from first_error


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
