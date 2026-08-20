"""网页抓取 + 正文提取（httpx + BeautifulSoup）。

- fetch()：mock 模式返回 mock_fetch；否则走 _real_fetch。
- 正文提取优先级：article → main → body；去 script/style/nav/header/footer 等。
- 清洗：去空白行，截断 8000 字符（防 token 爆）。
- fetch_batch：asyncio.Semaphore 并发，单 URL 失败不影响其他。
- 错误码：blocked|status|timeout|network。
"""

from __future__ import annotations

import asyncio

import httpx
from bs4 import BeautifulSoup
from loguru import logger

from .config import get_settings

_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)


class FetchError(Exception):
    def __init__(self, message: str, error_code: str = "fetch") -> None:
        super().__init__(message)
        self.error_code = error_code  # blocked|status|timeout|network


_SLEEP = asyncio.sleep  # 可被测试 monkeypatch 以消除退避等待


async def fetch(
    url: str,
    timeout: float | None = None,
    *,
    client: httpx.AsyncClient | None = None,
    sleep=None,
) -> str:
    """抓取单个 URL。mock 模式返回固定文本。"""
    if timeout is None:
        timeout = get_settings().FETCH_TIMEOUT
    if get_settings().is_mock():
        from .mock import mock_fetch

        return await mock_fetch(url, timeout)
    return await _real_fetch(url, timeout, client, sleep)


async def _real_fetch(
    url: str,
    timeout: float | None = None,
    client: httpx.AsyncClient | None = None,
    sleep=None,
) -> str:
    if timeout is None:
        timeout = get_settings().FETCH_TIMEOUT
    own = client is None
    client = client or httpx.AsyncClient(
        timeout=timeout, follow_redirects=True, headers={"User-Agent": _UA}
    )
    do_sleep = sleep or _SLEEP
    try:
        resp = await _get_with_retries(client, url, do_sleep)
        if resp.status_code == 403:
            raise FetchError("blocked (403)", "blocked")
        if resp.status_code >= 400:
            raise FetchError(f"status {resp.status_code}", "status")
        text = _extract(resp.text)
        return text[:8000]
    finally:
        if own:
            await client.aclose()


async def _get_with_retries(client: httpx.AsyncClient, url: str, sleep) -> httpx.Response:
    """网络/超时重试（指数退避 1/2/4），次数取自 MAX_FETCH_RETRIES。"""
    max_retries = get_settings().MAX_FETCH_RETRIES
    last: Exception | None = None
    code = "network"
    for attempt in range(max_retries):
        try:
            return await client.get(url)
        except httpx.TimeoutException as e:
            last = e
            code = "timeout"
        except httpx.HTTPError as e:
            last = e
            code = "network"
        if attempt < max_retries - 1:
            await sleep(2**attempt)
    raise FetchError(str(last) if last else "fetch failed", code) from last


def _clean_lines(text: str) -> str:
    """去空白行并 strip 每行。"""
    return "\n".join(ln.strip() for ln in text.splitlines() if ln.strip())


def _extract(html: str) -> str:
    """正文提取：语义容器优先（article→main 命中即用），未命中取 body 文本最长块。

    噪声标签（script/style/nav/header/footer/aside/form/noscript）先去除。
    """
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "nav", "header", "footer", "aside", "form", "noscript"]):
        tag.decompose()
    # 1. 语义容器优先：article 命中即用，否则 main
    for sel in ("article", "main"):
        node = soup.select_one(sel)
        if node:
            text = _clean_lines(node.get_text(separator="\n"))
            if text:
                return text
    # 2. 未命中语义容器：body 内取文本最长的块级容器（文本密度最高块）
    body = soup.body or soup
    best = ""
    for node in body.find_all(["div", "section", "article", "main", "td", "li", "blockquote"]):
        t = _clean_lines(node.get_text(separator="\n"))
        if len(t) > len(best):
            best = t
    if best:
        return best
    return _clean_lines(body.get_text(separator="\n"))


async def fetch_batch(urls: list[str], concurrency: int = 3) -> dict[str, str]:
    """并发抓取；单 URL 失败返回空串，不影响其他。"""
    sem = asyncio.Semaphore(concurrency)

    async def _one(u: str) -> tuple[str, str]:
        async with sem:
            try:
                return u, await fetch(u)
            except FetchError as e:
                logger.warning(f"fetch {u} failed: {e.error_code}")
                return u, ""

    pairs = await asyncio.gather(*[_one(u) for u in urls])
    return dict(pairs)
