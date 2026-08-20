"""抓取测试：mock 文本、真实路径错误分类（403/500/超时/成功）、正文提取、批量。

- mock 路径用 mock_settings（fetch() 走 mock_fetch）。
- 真实路径用注入 httpx.MockTransport 的 client（real_settings），不触网。
- _extract 纯函数测试正文提取优先级。
"""

from __future__ import annotations

import httpx
import pytest
from app.infra.fetch import FetchError, _extract, fetch, fetch_batch

# ===== Mock 路径 =====


async def test_mock_fetch_returns_text(mock_settings):
    text = await fetch("https://www.coze.cn")
    assert "Coze" in text
    assert len(text) > 50


# ===== 真实路径：错误分类 =====


async def test_real_fetch_403_blocked(real_settings, mock_httpx_factory, no_sleep):
    def handler(_req):
        return httpx.Response(403)

    client = mock_httpx_factory(handler)
    with pytest.raises(FetchError) as ei:
        await fetch("https://blocked.com", client=client, sleep=no_sleep)
    assert ei.value.error_code == "blocked"
    await client.aclose()


async def test_real_fetch_500_status(real_settings, mock_httpx_factory, no_sleep):
    def handler(_req):
        return httpx.Response(500)

    client = mock_httpx_factory(handler)
    with pytest.raises(FetchError) as ei:
        await fetch("https://x.com", client=client, sleep=no_sleep)
    assert ei.value.error_code == "status"
    await client.aclose()


async def test_real_fetch_timeout_retries(real_settings, mock_httpx_factory, no_sleep):
    """连续超时 → 重试 3 次后抛 FetchError(timeout)。"""
    calls = []

    def handler(req):
        calls.append(req)
        raise httpx.TimeoutException("timeout")

    client = mock_httpx_factory(handler)
    with pytest.raises(FetchError) as ei:
        await fetch("https://slow.com", client=client, sleep=no_sleep)
    assert ei.value.error_code == "timeout"
    assert len(calls) == 3  # 重试 3 次
    await client.aclose()


async def test_real_fetch_network_error(real_settings, mock_httpx_factory, no_sleep):
    def handler(_req):
        raise httpx.ConnectError("network down")

    client = mock_httpx_factory(handler)
    with pytest.raises(FetchError) as ei:
        await fetch("https://x.com", client=client, sleep=no_sleep)
    assert ei.value.error_code == "network"
    await client.aclose()


# ===== 真实路径：成功 + 正文提取 + 截断 =====


async def test_real_fetch_success_extracts_article(real_settings, mock_httpx_factory, no_sleep):
    html = (
        "<html><body>"
        "<nav>导航栏</nav><header>头部</header>"
        "<article><p>这是正文，较长内容。</p></article>"
        "<footer>页脚</footer>"
        "</body></html>"
    )

    def handler(_req):
        return httpx.Response(200, text=html)

    client = mock_httpx_factory(handler)
    text = await fetch("https://ok.com", client=client, sleep=no_sleep)
    assert "正文" in text
    assert "导航" not in text  # nav 去噪
    assert "页脚" not in text  # footer 去噪
    await client.aclose()


async def test_real_fetch_truncates_8000(real_settings, mock_httpx_factory, no_sleep):
    """超长正文截断至 8000 字符。"""
    html = f"<html><body><article>{'A' * 12000}</article></body></html>"

    def handler(_req):
        return httpx.Response(200, text=html)

    client = mock_httpx_factory(handler)
    text = await fetch("https://long.com", client=client, sleep=no_sleep)
    assert len(text) == 8000
    await client.aclose()


async def test_real_fetch_empty_body_returns_empty(real_settings, mock_httpx_factory, no_sleep):
    """空正文 → 返回空串（上层标记 failed）。"""
    html = "<html><body><script>ad</script></body></html>"

    def handler(_req):
        return httpx.Response(200, text=html)

    client = mock_httpx_factory(handler)
    text = await fetch("https://x.com", client=client, sleep=no_sleep)
    assert text == ""
    await client.aclose()


# ===== _extract 纯函数 =====


def test_extract_prefers_article_semantic():
    """语义容器优先：article 命中即用，不含 body 其他内容。"""
    html = (
        "<html><body>"
        "<nav>导航栏</nav>"
        "<div>短的 div 文本</div>"
        "<article>这是 article 正文，较长内容在这里。</article>"
        "</body></html>"
    )
    text = _extract(html)
    assert "article 正文" in text
    assert "短的 div" not in text  # article 命中，不含 body 的 div
    assert "导航栏" not in text  # nav 去噪


def test_extract_falls_back_to_body():
    html = "<html><body><div>只有 body 内容</div></body></html>"
    text = _extract(html)
    assert "只有 body 内容" in text


def test_extract_strips_noise_tags():
    html = (
        "<html><body>"
        "<script>var x=1;</script><style>.a{}</style>"
        "<nav>菜单</nav><footer>底部</footer><aside>侧栏</aside>"
        "<article>正文段落。</article>"
        "</body></html>"
    )
    text = _extract(html)
    assert "正文段落" in text
    for noise in ("var x=1", ".a{}", "菜单", "底部", "侧栏"):
        assert noise not in text


# ===== fetch_batch（mock 模式，不触网）=====


async def test_fetch_batch_mock_concurrent(mock_settings):
    urls = ["https://a.com", "https://b.com", "https://c.com"]
    res = await fetch_batch(urls, concurrency=3)
    assert len(res) == 3
    assert all("Coze" in v for v in res.values())
