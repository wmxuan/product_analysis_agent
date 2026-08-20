"""文本向量化（OpenAI 兼容 API，批量）。

- 分批（batch_size/批）POST /embeddings，重试 ≤3（指数退避）。
- 校验维度 = EMBEDDING_DIM，不一致抛错。
- mock 模式由 MockEmbeddingClient 提供（确定性随机向量）。
"""

from __future__ import annotations

import asyncio

import httpx

from .config import Settings


class EmbeddingError(Exception):
    def __init__(self, message: str, error_code: str = "embedding") -> None:
        super().__init__(message)
        self.error_code = error_code  # rate_limit|timeout|network|dim|api


class EmbeddingClient:
    def __init__(
        self, settings: Settings, client: httpx.AsyncClient | None = None, sleep=None
    ) -> None:
        self.settings = settings
        self._client = client or httpx.AsyncClient(timeout=30.0)
        self._sleep = sleep or asyncio.sleep
        self._own = client is None

    async def embed(self, texts: list[str], batch_size: int = 50) -> list[list[float]]:
        if not texts:
            return []
        out: list[list[float]] = []
        for i in range(0, len(texts), batch_size):
            batch = [t[:8000] for t in texts[i : i + batch_size]]
            out.extend(await self._embed_batch(batch))
        return out

    async def embed_one(self, text: str) -> list[float]:
        res = await self.embed([text])
        return res[0]

    async def _embed_batch(self, batch: list[str]) -> list[list[float]]:
        last: EmbeddingError | None = None
        for attempt in range(self.settings.MAX_EMBEDDING_RETRIES):
            try:
                vecs = await self._post(batch)
                return vecs
            except EmbeddingError as e:
                last = e
                if e.error_code == "dim":
                    raise  # 维度错误不可重试
                if attempt < self.settings.MAX_EMBEDDING_RETRIES - 1:
                    await self._sleep(2**attempt)
        raise last or EmbeddingError("unknown", "api")

    async def _post(self, batch: list[str]) -> list[list[float]]:
        base = (self.settings.EMBEDDING_BASE_URL or "").rstrip("/")
        url = f"{base}/embeddings"
        try:
            resp = await self._client.post(
                url,
                json={"input": batch, "model": self.settings.EMBEDDING_MODEL},
                headers={"Authorization": f"Bearer {self.settings.EMBEDDING_API_KEY}"},
            )
        except httpx.TimeoutException as e:
            raise EmbeddingError(str(e), "timeout") from e
        except httpx.HTTPError as e:
            raise EmbeddingError(str(e), "network") from e
        if resp.status_code == 429:
            raise EmbeddingError("rate limit (429)", "rate_limit")
        if resp.status_code >= 400:
            raise EmbeddingError(f"status {resp.status_code}", "api")
        data = resp.json()
        vecs: list[list[float]] = []
        for item in data.get("data", []):
            v = item.get("embedding") or []
            if len(v) != self.settings.EMBEDDING_DIM:
                raise EmbeddingError(
                    f"dim mismatch: got {len(v)}, expect {self.settings.EMBEDDING_DIM}",
                    "dim",
                )
            vecs.append(v)
        return vecs

    async def close(self) -> None:
        if self._own:
            await self._client.aclose()


def get_embedding(settings: Settings):
    """工厂：mock 模式返回 MockEmbeddingClient，否则 EmbeddingClient。"""
    if settings.is_embedding_mock():
        from .mock import MockEmbeddingClient

        return MockEmbeddingClient(settings)
    return EmbeddingClient(settings)
