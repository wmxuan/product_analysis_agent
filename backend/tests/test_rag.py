"""RAG 双 scope 检索测试。"""

from __future__ import annotations

from app.agent import rag
from app.models import Report


def test_split_text_short_aggregated():
    """短段落聚拢为一块。"""
    chunks = rag.split_text("段落一\n\n段落二\n\n段落三")
    assert len(chunks) == 1
    assert "段落一" in chunks[0] and "段落三" in chunks[0]


def test_split_text_long_hard_cut():
    """超长段落按 max_len 硬切。"""
    long = "x" * 2500
    chunks = rag.split_text(long, max_len=1000)
    assert len(chunks) == 3  # 1000+1000+500
    assert all(len(c) <= 1000 for c in chunks)


def test_split_text_empty():
    assert rag.split_text("") == []


def test_split_text_semantic_boundary():
    """双换行分段，段内不硬切。"""
    chunks = rag.split_text("标题一\n内容\n\n标题二\n内容")
    assert len(chunks) == 1  # 总长 <1000 聚一起
    assert "标题一" in chunks[0] and "标题二" in chunks[0]


async def test_upsert_and_search_current(db, mock_emb):
    """入库 → current 检索命中且排序正确。"""
    n = await rag.upsert_chunks(
        "t1", "Coze 是 AI 平台。定价按量。功能丰富。", "https://coze.cn", mock_emb, db
    )
    assert n > 0
    hits = await rag.search_current("t1", "Coze", 5, mock_emb, db)
    assert len(hits) > 0
    assert all(h.source_url == "https://coze.cn" for h in hits)
    # 余弦排序：score 递减
    scores = [h.score for h in hits]
    assert scores == sorted(scores, reverse=True)


async def test_search_knowledge_confirmed_only(db, mock_emb):
    """knowledge 检索只命中 confirmed 块。"""
    await rag.upsert_chunks("t1", "Coze AI 平台", "https://coze.cn", mock_emb, db)
    hits = await rag.search_knowledge("Coze", 5, mock_emb, db, exclude_task=None)
    assert len(hits) == 0  # 未 confirmed 不命中
    await db.mark_confirmed("t1")
    hits = await rag.search_knowledge("Coze", 5, mock_emb, db, exclude_task=None)
    assert len(hits) > 0


async def test_search_knowledge_exclude_task(db, mock_emb):
    """exclude_task 生效：排除指定任务的块。"""
    await rag.upsert_chunks("t1", "Coze AI 平台", "https://coze.cn", mock_emb, db)
    await rag.upsert_chunks("t2", "Dify AI 平台", "https://dify.cn", mock_emb, db)
    await db.mark_confirmed("t1")
    await db.mark_confirmed("t2")
    hits = await rag.search_knowledge("AI", 10, mock_emb, db, exclude_task="t1")
    assert len(hits) > 0
    assert all(h.task_id == "t2" for h in hits)  # t1 被排除


async def test_index_report_searchable(db, mock_emb):
    """报告切块入库（is_confirmed=1）后知识检索命中且 is_report=True。"""
    report = Report(
        task_id="t1",
        sections=[
            {"title": "定位", "content": "Coze 是字节推出的 AI 应用开发平台。", "citations": []}
        ],
        coverage={},
        status="draft",
    )
    n = await rag.index_report(report, mock_emb, db)
    assert n > 0
    hits = await rag.search_knowledge("Coze", 5, mock_emb, db, exclude_task=None)
    assert any(h.is_report for h in hits)
    assert all(h.source_url.startswith("report://") for h in hits if h.is_report)


async def test_upsert_empty_content(db, mock_emb):
    """空内容不入库。"""
    n = await rag.upsert_chunks("t1", "", "https://coze.cn", mock_emb, db)
    assert n == 0


async def test_upsert_duplicate_url(db, mock_emb):
    """URL 重复（UNIQUE 冲突）查回 source_id 继续入库。"""
    await rag.upsert_chunks("t1", "内容一", "https://coze.cn", mock_emb, db)
    n2 = await rag.upsert_chunks("t1", "内容二", "https://coze.cn", mock_emb, db)
    assert n2 > 0  # 查回 source_id，仍入库
    chunks = await db.search_chunks("t1", limit=100)
    assert len(chunks) >= 2
