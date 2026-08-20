"""双 scope 检索：动态库入库/检索 + 长期记忆检索（RAG 双模式核心）。

- search_current：本任务动态库（db.search_chunks，按余弦排序）
- search_knowledge：跨任务长期记忆（db.search_knowledge，只查 confirmed 块/报告块）
- index_report：报告 confirmed 时切块入库（source_url=report://task_id，is_confirmed=1）

混合检索提示：v1 纯向量；v2 可加关键词（BM25 手写），届时在此扩展。
"""

from __future__ import annotations

import math

from app.infra.db import Database
from app.infra.embedding import EmbeddingClient
from app.models import Chunk, ChunkScore, KnowledgeHit, Report

_MAX_CHUNK_LEN = 1000  # 每块字符上限


def _cosine(a: list[float], b: list[float]) -> float:
    """余弦相似度（与 db 层一致）。"""
    if not a or not b:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def split_text(content: str, max_len: int = _MAX_CHUNK_LEN) -> list[str]:
    """切分：按段落聚拢，每块 ≤max_len；超长段落按 max_len 硬切；语义边界优先（双换行分段）。"""
    if not content:
        return []
    paragraphs = [p.strip() for p in content.split("\n\n") if p.strip()]
    chunks: list[str] = []
    buf = ""
    for p in paragraphs:
        if len(p) > max_len:
            if buf:
                chunks.append(buf)
                buf = ""
            for i in range(0, len(p), max_len):
                chunks.append(p[i : i + max_len])
        elif len(buf) + len(p) + 2 > max_len:
            if buf:
                chunks.append(buf)
            buf = p
        else:
            buf = f"{buf}\n\n{p}" if buf else p
    if buf:
        chunks.append(buf)
    return chunks


async def upsert_chunks(
    task_id: str,
    content: str,
    source_url: str,
    embedding: EmbeddingClient,
    db: Database,
) -> int:
    """切分 → embedding → db.insert_chunks。返回插入块数。

    URL UNIQUE 冲突时查回现有 source_id。embedding 空块由 db 层跳过。
    """
    texts = split_text(content)
    if not texts:
        return 0
    source = await db.insert_source(task_id, source_url, title=source_url)
    source_id = source.id if source else None
    if source_id is None:  # URL 已存在，查回
        sources = await db.get_sources(task_id)
        src = next((s for s in sources if s.url == source_url), None)
        source_id = src.id if src else None
    if source_id is None:
        return 0
    vecs = await embedding.embed(texts)
    objs = [
        Chunk(
            task_id=task_id,
            source_id=source_id,
            content=t,
            embedding=v,
            source_url=source_url,
        )
        for t, v in zip(texts, vecs, strict=False)
        if v
    ]
    return await db.insert_chunks(objs)


async def search_current(
    task_id: str,
    query: str,
    top_k: int,
    embedding: EmbeddingClient,
    db: Database,
) -> list[ChunkScore]:
    """当前任务动态库检索：query→向量→db.search_chunks（余弦排序）→top_k。"""
    qvec = await embedding.embed_one(query)
    chunks = await db.search_chunks(task_id, query_vec=qvec, limit=top_k)
    return [
        ChunkScore(
            content=c.content,
            source_url=c.source_url,
            score=_cosine(qvec, c.embedding),
            task_id=task_id,
            source_id=c.id,
        )
        for c in chunks
    ]


async def search_knowledge(
    query: str,
    top_k: int,
    embedding: EmbeddingClient,
    db: Database,
    exclude_task: str | None = None,
) -> list[KnowledgeHit]:
    """长期记忆检索：confirmed 块 + 报告块（跨任务）。

    报告块由 index_report 写入（source_url=report://，is_confirmed=1）。
    """
    qvec = await embedding.embed_one(query)
    chunks = await db.search_knowledge(qvec, top_k=top_k, exclude_task=exclude_task)
    return [
        KnowledgeHit(
            task_id=c.task_id,
            content=c.content,
            source_url=c.source_url,
            score=_cosine(qvec, c.embedding),
            is_report=c.source_url.startswith("report://"),
        )
        for c in chunks
    ]


async def index_report(report: Report, embedding: EmbeddingClient, db: Database) -> int:
    """报告 confirmed 时把 sections 文本切块入库，供知识检索命中历史报告。

    source_url=report://task_id 标记报告块；source_id=0 表示非真实来源；
    is_confirmed=1 使 search_knowledge 能命中。
    """
    parts: list[str] = []
    for sec in report.sections or []:
        if isinstance(sec, dict):
            title = sec.get("title", "")
            body = sec.get("content", "")
            parts.append(f"{title}\n{body}" if title else body)
        else:
            parts.append(str(sec))
    text = "\n\n".join(p for p in parts if p.strip())
    texts = split_text(text)
    if not texts:
        return 0
    vecs = await embedding.embed(texts)
    source_url = f"report://{report.task_id}"
    objs = [
        Chunk(
            task_id=report.task_id,
            source_id=0,
            content=t,
            embedding=v,
            source_url=source_url,
            is_confirmed=1,
        )
        for t, v in zip(texts, vecs, strict=False)
        if v
    ]
    return await db.insert_chunks(objs)
