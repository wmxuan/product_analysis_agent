"""6 节报告写作测试。"""

from __future__ import annotations

import pytest
from app.agent import rag
from app.agent.writer import SECTION_TEMPLATE, SectionOutput, write_report
from app.models import KnowledgeHit

pytestmark = pytest.mark.asyncio


async def _seed(db, mock_emb, task_id: str, content: str, url: str = "https://coze.cn") -> int:
    return await rag.upsert_chunks(task_id, content, url, mock_emb, db)


async def test_write_report_six_sections(db, mock_emb, fake_llm):
    """生成 6 节报告；coverage 含 6 键；引用为已抓来源子集。"""
    t = await db.create_task("研究 Coze", "Coze", "AI 平台", "standard")
    await _seed(db, mock_emb, t.id, "Coze 是字节 AI 应用开发平台。定价按量付费。功能丰富。")
    fake_llm.enqueue(
        SectionOutput,
        SectionOutput(content="Coze 是字节 AI 平台", citations=["https://coze.cn"]),
    )
    rep = await write_report(t.id, {}, db=db, llm=fake_llm, embedding=mock_emb)
    assert len(rep.sections) == 6
    assert all(isinstance(s, dict) for s in rep.sections)
    assert len(rep.coverage) == 6


async def test_no_material_section_marks_insufficient(db, mock_emb, fake_llm):
    """无任何素材的节标注「数据不足」，不调 LLM。"""
    t = await db.create_task("研究 X", "X", None, "standard")
    rep = await write_report(t.id, {}, db=db, llm=fake_llm, embedding=mock_emb)
    for sec in rep.sections:
        assert "数据不足" in sec["content"]
    # 未调 LLM（fake_llm.calls 为空）
    assert len(fake_llm.calls) == 0


async def test_invalid_citation_dropped(db, mock_emb, fake_llm):
    """LLM 返回不在来源集合的 URL → writer 丢弃该引用。"""
    t = await db.create_task("研究 Coze", "Coze", "AI", "standard")
    await _seed(db, mock_emb, t.id, "Coze 是 AI 平台")
    fake_llm.enqueue(
        SectionOutput,
        SectionOutput(
            content="Coze 是 AI 平台",
            citations=["https://coze.cn", "https://bogus.example/x"],  # 后者不在来源
        ),
    )
    rep = await write_report(t.id, {}, db=db, llm=fake_llm, embedding=mock_emb)
    cites = rep.sections[0]["citations"]
    assert "https://coze.cn" in cites
    assert "https://bogus.example/x" not in cites


async def test_version_increment_on_rewrite(db, mock_emb, fake_llm):
    """二次写入 → version 递增。"""
    t = await db.create_task("研究 Coze", "Coze", "AI", "standard")
    await _seed(db, mock_emb, t.id, "Coze 是 AI 平台")
    fake_llm.enqueue(SectionOutput, SectionOutput(content="v1", citations=["https://coze.cn"]))
    r1 = await write_report(t.id, {}, db=db, llm=fake_llm, embedding=mock_emb)
    assert r1.version == 1
    fake_llm.enqueue(SectionOutput, SectionOutput(content="v2", citations=["https://coze.cn"]))
    r2 = await write_report(t.id, {}, db=db, llm=fake_llm, embedding=mock_emb)
    assert r2.version == 2


async def test_incremental_sections_preserves_others(db, mock_emb, fake_llm):
    """incremental_sections 重写指定节，其余保留。"""
    t = await db.create_task("研究 Coze", "Coze", "AI", "standard")
    await _seed(db, mock_emb, t.id, "Coze 是 AI 平台")
    fake_llm.enqueue(
        SectionOutput, SectionOutput(content="初始第1节", citations=["https://coze.cn"])
    )
    r1 = await write_report(t.id, {}, db=db, llm=fake_llm, embedding=mock_emb)
    assert r1.sections[0]["content"] == "初始第1节"
    # 仅重写第 2 节
    fake_llm.enqueue(SectionOutput, SectionOutput(content="新第2节", citations=["https://coze.cn"]))
    r2 = await write_report(
        t.id, {}, db=db, llm=fake_llm, embedding=mock_emb, incremental_sections=[2]
    )
    assert r2.sections[1]["content"] == "新第2节"
    # 第 1 节保留
    assert r2.sections[0]["content"] == "初始第1节"


async def test_base_hits_appear_in_context(db, mock_emb, fake_llm):
    """verify 策略：base_hits 历史命中进入素材上下文（不报数据不足）。"""
    t = await db.create_task("研究 Coze", "Coze", "AI", "standard")
    # 不入库任何当前 chunk，仅给历史命中
    base = [
        KnowledgeHit(
            task_id="old",
            content="历史 Coze 定价",
            source_url="report://old",
            score=0.8,
            is_report=True,
        )
    ]
    fake_llm.enqueue(SectionOutput, SectionOutput(content="基于历史", citations=[]))
    await write_report(t.id, {}, base_hits=base, db=db, llm=fake_llm, embedding=mock_emb)
    # 有历史命中时不会标数据不足（调了 LLM）
    assert fake_llm.calls  # 至少一次 LLM 调用


async def test_section_template_has_six_sections():
    """模板覆盖 1-6 节且每节有 title/min_citations。"""
    assert set(SECTION_TEMPLATE.keys()) == {1, 2, 3, 4, 5, 6}
    for v in SECTION_TEMPLATE.values():
        assert "title" in v and "query_hint" in v and v["min_citations"] >= 1
