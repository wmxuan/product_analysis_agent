"""搜索适配器测试：mock 适配器、Serper 429/超时/成功、去重。

- mock 路径用 MockSearchAdapter（mock_settings）。
- 真实路径用注入 httpx.MockTransport 的 SerperAdapter（real_settings），不触网。
- DuckDuckGoAdapter 真实搜索放 smoke，单元测试不触网。
"""

from __future__ import annotations

import asyncio

import httpx
import pytest
from app.infra.mock import MockSearchAdapter
from app.infra.search import (
    SearchError,
    SerperAdapter,
    _dedupe,
    get_search_adapter,
)
from app.models import SearchResult


def _serper_ready(real_settings):
    """把 real_settings 切到 serper 提供方并配 Key。"""
    real_settings.SEARCH_PROVIDER = "serper"
    real_settings.SERPER_API_KEY = "serper-key"
    return real_settings


# ===== Mock 适配器 =====


async def test_mock_adapter_returns_5(mock_settings):
    adapter = get_search_adapter(mock_settings)
    assert isinstance(adapter, MockSearchAdapter)
    res = await adapter.search("Coze")
    assert len(res) == 5
    assert res[0].url == "https://www.coze.cn"


async def test_mock_adapter_max_results(mock_settings):
    adapter = get_search_adapter(mock_settings)
    res = await adapter.search("x", max_results=2)
    assert len(res) == 2


def test_get_search_adapter_factory_mock(mock_settings):
    assert isinstance(get_search_adapter(mock_settings), MockSearchAdapter)


# ===== 去重 / snippet 截断 =====


def test_dedupe_by_url_and_truncate():
    res = [
        SearchResult(title="a", url="u1", snippet="s"),
        SearchResult(title="b", url="u1", snippet="s"),  # 重复 URL
        SearchResult(title="c", url="", snippet="s"),  # 空 URL 跳过
        SearchResult(title="d", url="u2", snippet="x" * 300),  # snippet 截断 200
    ]
    out = _dedupe(res)
    assert len(out) == 2
    assert out[0].url == "u1"
    assert out[1].url == "u2"
    assert len(out[1].snippet) == 200


# ===== Serper 真实路径（注入 MockTransport）=====


async def test_serper_success(real_settings, mock_httpx_factory):
    s = _serper_ready(real_settings)

    def handler(_req):
        return httpx.Response(
            200,
            json={
                "organic": [
                    {"title": "R1", "link": "https://a.com", "snippet": "s1"},
                    {"title": "R2", "link": "https://b.com", "snippet": "s2"},
                ]
            },
        )

    client = mock_httpx_factory(handler)
    adapter = SerperAdapter(s, client=client)
    res = await adapter.search("x")
    assert len(res) == 2
    assert res[0].title == "R1"
    assert res[1].url == "https://b.com"
    await client.aclose()


async def test_serper_429_retry_then_success(
    real_settings, mock_httpx_factory, no_sleep, monkeypatch
):
    """首次 429 → 重试 → 第 2 次成功。"""
    s = _serper_ready(real_settings)
    monkeypatch.setattr(asyncio, "sleep", no_sleep)  # 消除 429 重试退避
    state = {"n": 0}

    def handler(_req):
        state["n"] += 1
        if state["n"] == 1:
            return httpx.Response(429)
        return httpx.Response(
            200,
            json={"organic": [{"title": "R", "link": "https://a.com", "snippet": "s"}]},
        )

    client = mock_httpx_factory(handler)
    adapter = SerperAdapter(s, client=client)
    res = await adapter.search("x")
    assert len(res) == 1
    assert state["n"] == 2  # 重试 1 次
    await client.aclose()


async def test_serper_429_exhausted_raises_rate_limit(
    real_settings, mock_httpx_factory, no_sleep, monkeypatch
):
    """连续 429 → 抛 SearchError(rate_limit)。"""
    s = _serper_ready(real_settings)
    monkeypatch.setattr(asyncio, "sleep", no_sleep)

    def handler(_req):
        return httpx.Response(429)

    client = mock_httpx_factory(handler)
    adapter = SerperAdapter(s, client=client)
    with pytest.raises(SearchError) as ei:
        await adapter.search("x")
    assert ei.value.error_code == "rate_limit"
    await client.aclose()


async def test_serper_timeout(real_settings, mock_httpx_factory):
    s = _serper_ready(real_settings)

    def handler(_req):
        raise httpx.TimeoutException("timeout")

    client = mock_httpx_factory(handler)
    adapter = SerperAdapter(s, client=client)
    with pytest.raises(SearchError) as ei:
        await adapter.search("x")
    assert ei.value.error_code == "timeout"
    await client.aclose()


async def test_serper_network_error(real_settings, mock_httpx_factory):
    s = _serper_ready(real_settings)

    def handler(_req):
        raise httpx.ConnectError("network down")

    client = mock_httpx_factory(handler)
    adapter = SerperAdapter(s, client=client)
    with pytest.raises(SearchError) as ei:
        await adapter.search("x")
    assert ei.value.error_code == "network"
    await client.aclose()


async def test_serper_api_error_status(real_settings, mock_httpx_factory):
    s = _serper_ready(real_settings)

    def handler(_req):
        return httpx.Response(500)

    client = mock_httpx_factory(handler)
    adapter = SerperAdapter(s, client=client)
    with pytest.raises(SearchError) as ei:
        await adapter.search("x")
    assert ei.value.error_code == "api"
    await client.aclose()


async def test_serper_empty_results(real_settings, mock_httpx_factory):
    """空结果 → 返回空列表（不抛错）。"""
    s = _serper_ready(real_settings)

    def handler(_req):
        return httpx.Response(200, json={"organic": []})

    client = mock_httpx_factory(handler)
    adapter = SerperAdapter(s, client=client)
    res = await adapter.search("x")
    assert res == []
    await client.aclose()
