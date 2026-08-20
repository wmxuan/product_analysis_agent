"""Embedding 测试：mock 维度/确定性/批量、真实路径维度校验/429/超时/分批。

- mock 路径用 MockEmbeddingClient（mock_settings）。
- 真实路径用注入 httpx.MockTransport 的 EmbeddingClient（real_settings），不触网。
"""

from __future__ import annotations

import json

import httpx
import pytest
from app.infra.embedding import EmbeddingClient, EmbeddingError, get_embedding
from app.infra.mock import MockEmbeddingClient


def _emb_ready(real_settings):
    """把 real_settings 切到 embedding 真实模式（配 Base URL + Key）。"""
    real_settings.EMBEDDING_BASE_URL = "https://emb.test"
    real_settings.EMBEDDING_API_KEY = "emb-key"
    return real_settings


# ===== Mock 路径 =====


async def test_mock_embed_dim(mock_settings):
    emb = get_embedding(mock_settings)
    assert isinstance(emb, MockEmbeddingClient)
    vecs = await emb.embed(["hello"])
    assert len(vecs) == 1
    assert len(vecs[0]) == mock_settings.EMBEDDING_DIM


async def test_mock_embed_deterministic(mock_settings):
    emb = get_embedding(mock_settings)
    v1 = await emb.embed_one("same text")
    v2 = await emb.embed_one("same text")
    assert v1 == v2  # 由文本哈希派生，确定性可复现


async def test_mock_embed_distinguishes_text(mock_settings):
    emb = get_embedding(mock_settings)
    v1 = await emb.embed_one("text A")
    v2 = await emb.embed_one("text B")
    assert v1 != v2


async def test_mock_embed_empty(mock_settings):
    emb = get_embedding(mock_settings)
    assert await emb.embed([]) == []


async def test_mock_embed_batch_size(mock_settings):
    emb = get_embedding(mock_settings)
    texts = [f"text {i}" for i in range(120)]
    vecs = await emb.embed(texts, batch_size=50)
    assert len(vecs) == 120
    assert all(len(v) == mock_settings.EMBEDDING_DIM for v in vecs)


def test_get_embedding_factory_mock(mock_settings):
    assert isinstance(get_embedding(mock_settings), MockEmbeddingClient)


def test_get_embedding_factory_real(real_settings):
    # real_settings 配了 EMBEDDING_API_KEY → is_embedding_mock() False
    assert isinstance(get_embedding(real_settings), EmbeddingClient)


# ===== 真实路径（注入 MockTransport）=====


async def test_real_embed_success(real_settings, mock_httpx_factory, no_sleep):
    s = _emb_ready(real_settings)
    dim = s.EMBEDDING_DIM

    def handler(req):
        assert req.url.path == "/embeddings"
        body = json.loads(req.content)
        assert "input" in body
        return httpx.Response(
            200,
            json={"data": [{"embedding": [0.1] * dim} for _ in body["input"]]},
        )

    client = mock_httpx_factory(handler)
    emb = EmbeddingClient(s, client=client, sleep=no_sleep)
    vecs = await emb.embed(["a", "b"])
    assert len(vecs) == 2
    assert all(len(v) == dim for v in vecs)
    await client.aclose()


async def test_real_embed_one(real_settings, mock_httpx_factory, no_sleep):
    s = _emb_ready(real_settings)
    dim = s.EMBEDDING_DIM

    def handler(_req):
        return httpx.Response(200, json={"data": [{"embedding": [0.2] * dim}]})

    client = mock_httpx_factory(handler)
    emb = EmbeddingClient(s, client=client, sleep=no_sleep)
    v = await emb.embed_one("single")
    assert len(v) == dim
    await client.aclose()


async def test_real_embed_dim_mismatch_no_retry(real_settings, mock_httpx_factory, no_sleep):
    """维度不一致 → EmbeddingError(dim)，不重试。"""
    s = _emb_ready(real_settings)
    calls = []

    def handler(_req):
        calls.append(1)
        return httpx.Response(200, json={"data": [{"embedding": [0.1, 0.2]}]})  # dim=2

    client = mock_httpx_factory(handler)
    emb = EmbeddingClient(s, client=client, sleep=no_sleep)
    with pytest.raises(EmbeddingError) as ei:
        await emb.embed(["a"])
    assert ei.value.error_code == "dim"
    assert len(calls) == 1  # dim 错误不重试
    await client.aclose()


async def test_real_embed_429_retries(real_settings, mock_httpx_factory, no_sleep):
    """429 → 重试 3 次后抛 EmbeddingError(rate_limit)。"""
    s = _emb_ready(real_settings)
    calls = []

    def handler(_req):
        calls.append(1)
        return httpx.Response(429)

    client = mock_httpx_factory(handler)
    emb = EmbeddingClient(s, client=client, sleep=no_sleep)
    with pytest.raises(EmbeddingError) as ei:
        await emb.embed(["a"])
    assert ei.value.error_code == "rate_limit"
    assert len(calls) == s.MAX_EMBEDDING_RETRIES  # 重试 3 次
    await client.aclose()


async def test_real_embed_timeout(real_settings, mock_httpx_factory, no_sleep):
    s = _emb_ready(real_settings)

    def handler(_req):
        raise httpx.TimeoutException("timeout")

    client = mock_httpx_factory(handler)
    emb = EmbeddingClient(s, client=client, sleep=no_sleep)
    with pytest.raises(EmbeddingError) as ei:
        await emb.embed(["a"])
    assert ei.value.error_code == "timeout"
    await client.aclose()


async def test_real_embed_api_error(real_settings, mock_httpx_factory, no_sleep):
    s = _emb_ready(real_settings)

    def handler(_req):
        return httpx.Response(500)

    client = mock_httpx_factory(handler)
    emb = EmbeddingClient(s, client=client, sleep=no_sleep)
    with pytest.raises(EmbeddingError) as ei:
        await emb.embed(["a"])
    assert ei.value.error_code == "api"
    await client.aclose()


async def test_real_embed_batch_split(real_settings, mock_httpx_factory, no_sleep):
    """120 条按 batch_size=50 分 3 批，每批一次请求。"""
    s = _emb_ready(real_settings)
    dim = s.EMBEDDING_DIM
    batch_sizes: list[int] = []

    def handler(req):
        body = json.loads(req.content)
        batch_sizes.append(len(body["input"]))
        return httpx.Response(
            200,
            json={"data": [{"embedding": [0.1] * dim} for _ in body["input"]]},
        )

    client = mock_httpx_factory(handler)
    emb = EmbeddingClient(s, client=client, sleep=no_sleep)
    texts = [f"t{i}" for i in range(120)]
    vecs = await emb.embed(texts, batch_size=50)
    assert len(vecs) == 120
    assert batch_sizes == [50, 50, 20]  # 分 3 批
    await client.aclose()


async def test_real_embed_empty_input(real_settings, mock_httpx_factory, no_sleep):
    """空列表 → 返回空，不请求。"""
    s = _emb_ready(real_settings)
    calls = []

    def handler(_req):
        calls.append(1)
        return httpx.Response(200, json={"data": []})

    client = mock_httpx_factory(handler)
    emb = EmbeddingClient(s, client=client, sleep=no_sleep)
    vecs = await emb.embed([])
    assert vecs == []
    assert calls == []  # 空输入不发请求
    await client.aclose()
