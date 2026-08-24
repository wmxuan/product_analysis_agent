"""新鲜度三策略测试。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from app.agent.freshness import evaluate
from app.models import KnowledgeHit, Report

pytestmark = pytest.mark.asyncio


def _iso(days_ago: float) -> str:
    dt = datetime.now(timezone.utc) - timedelta(days=days_ago)
    return dt.isoformat()


async def _make_report(
    db, task_id: str, researched_at: str, volatility: str | None = None
) -> Report:
    rep = Report(
        task_id=task_id,
        sections=[{"title": "定位", "content": "Coze 是 AI 平台", "citations": []}],
        coverage={},
        status="confirmed",
        researched_at=researched_at,
        volatility=volatility,
    )
    await db.upsert_report(rep)
    return rep


async def test_no_hits_refresh(db):
    """无任何历史命中 → refresh。"""
    d = await evaluate([], db, None)
    assert d.strategy == "refresh"
    assert "无历史知识" in d.reason


async def test_only_chunk_hits_refresh(db):
    """仅 chunk 命中（无报告块）→ refresh。"""
    hits = [KnowledgeHit(task_id="other", content="...", source_url="https://x", score=0.5)]
    d = await evaluate(hits, db, None)
    assert d.strategy == "refresh"


async def test_report_fresh_reuse(db):
    """报告块命中 + 年龄 0 + 波动低 → reuse + 生成 reuse_keywords。"""
    other = await db.create_task("旧 Coze", "Coze", "AI", "standard")
    rep = Report(
        task_id=other.id,
        sections=[
            {"title": "定位", "content": "Coze 是 AI 平台，版本 2.0", "citations": []},
            {"title": "定价", "content": "99 元/月", "citations": []},
        ],
        coverage={},
        status="confirmed",
        researched_at=_iso(0),
        volatility="low",
    )
    await db.upsert_report(rep)
    hit = KnowledgeHit(
        task_id=other.id,
        content="Coze 报告",
        source_url=f"report://{other.id}",
        score=0.9,
        is_report=True,
    )
    d = await evaluate([hit], db, None)
    assert d.strategy == "reuse"
    # reuse_keywords：每节 title 最新验证 + 关键数字核实（内容里含数字） + 易变维度
    titles = {s["title"] for s in rep.sections}
    for t in titles:
        assert f"{t} 最新验证" in d.reuse_keywords
    # 定价节有数字 99 → 应有「定价 关键数字核实」；定位节有 2.0 →「定位 关键数字核实」
    assert "定价 关键数字核实" in d.reuse_keywords
    assert "定位 关键数字核实" in d.reuse_keywords
    # 易变维度基础核查
    for dim in ("定价", "最新功能", "最新动态"):
        assert dim in d.reuse_keywords


async def test_report_marked_stale_refresh(db):
    """报告 freshness_status=stale → 直接 refresh，不走 reuse/verify。"""
    other = await db.create_task("旧 Coze", "Coze", "AI", "standard")
    await _make_report(db, other.id, _iso(0), volatility="low")
    await db.update_freshness(other.id, "stale")
    hit = KnowledgeHit(
        task_id=other.id,
        content="Coze 报告",
        source_url=f"report://{other.id}",
        score=0.9,
        is_report=True,
    )
    d = await evaluate([hit], db, None)
    assert d.strategy == "refresh"
    assert "已标 stale" in d.reason


async def test_build_reuse_keywords_mixed_sections():
    """_build_reuse_keywords：只处理 dict sec，去重，≤10 条。"""
    from app.agent.freshness import _build_reuse_keywords

    sections = [
        {"title": "定位", "content": "Coze 是 AI 平台"},
        {"title": "定价", "content": "99 元/月"},
        "invalid_string",  # 非 dict 忽略
        {"title": "定位", "content": "重复节标题"},
        None,
    ]
    kws = _build_reuse_keywords(sections)
    # 非 dict 跳过；重复标题也会生成多条 keyword，但最终 dedup 保留首个
    assert "invalid_string" not in kws
    # 基础核查存在
    assert "定价" in kws
    assert len(kws) <= 10


async def test_report_medium_age_verify(db):
    """年龄 40 天（定价过期、功能有效）→ verify + 给出核查维度。"""
    other = await db.create_task("旧 Coze", "Coze", "AI", "standard")
    await _make_report(db, other.id, _iso(40), volatility="medium")
    hit = KnowledgeHit(
        task_id=other.id,
        content="Coze 报告",
        source_url=f"report://{other.id}",
        score=0.9,
        is_report=True,
    )
    d = await evaluate([hit], db, None)
    assert d.strategy == "verify"
    assert len(d.verify_keywords) > 0


async def test_report_old_refresh(db):
    """年龄 200 天 → refresh。"""
    other = await db.create_task("旧 Coze", "Coze", "AI", "standard")
    await _make_report(db, other.id, _iso(200), volatility="high")
    hit = KnowledgeHit(
        task_id=other.id,
        content="Coze 报告",
        source_url=f"report://{other.id}",
        score=0.9,
        is_report=True,
    )
    d = await evaluate([hit], db, None)
    assert d.strategy == "refresh"


async def test_missing_report_row_refresh(db):
    """命中报告块但 db 中报告已删除 → refresh（不崩）。"""
    hit = KnowledgeHit(
        task_id="ghost",
        content="...",
        source_url="report://ghost",
        score=0.9,
        is_report=True,
    )
    d = await evaluate([hit], db, None)
    assert d.strategy == "refresh"


async def test_llm_failure_does_not_crash(db, fake_llm):
    """LLM 评估过期维度抛错时决策仍正常返回（启发式兜底）。"""
    other = await db.create_task("旧 Coze", "Coze", "AI", "standard")
    await _make_report(db, other.id, _iso(40), volatility="medium")
    hit = KnowledgeHit(
        task_id=other.id,
        content="...",
        source_url=f"report://{other.id}",
        score=0.9,
        is_report=True,
    )
    from app.infra.llm import LLMError

    fake_llm.set_raise(LLMError("boom", "api"))
    d = await evaluate([hit], db, fake_llm)
    assert d.strategy in ("verify", "refresh")


async def test_filter_fresh_hits_drops_stale_and_aged_chunks(db):
    """非报告 chunk：超期或所属报告标 stale 的剔除；报告块和新鲜 chunk 保留。"""
    from app.agent.freshness import filter_fresh_hits

    t_stale = await db.create_task("A", "A", None, "standard")  # 时间新但标 stale
    t_aged = await db.create_task("B", "B", None, "standard")  # 超 60 天
    t_fresh = await db.create_task("C", "C", None, "standard")  # 新鲜
    t_ghost = await db.create_task("D", "D", None, "standard")  # 不插 report

    await _make_report(db, t_stale.id, _iso(10))
    await db.update_freshness(t_stale.id, "stale")
    await _make_report(db, t_aged.id, _iso(100))
    await _make_report(db, t_fresh.id, _iso(10))

    hits = [
        KnowledgeHit(task_id=t_stale.id, content="stale chunk", source_url="https://a", score=0.5),
        KnowledgeHit(task_id=t_aged.id, content="aged chunk", source_url="https://b", score=0.5),
        KnowledgeHit(task_id=t_fresh.id, content="fresh chunk", source_url="https://c", score=0.5),
        KnowledgeHit(task_id=t_ghost.id, content="ghost chunk", source_url="https://d", score=0.5),
        KnowledgeHit(
            task_id=t_fresh.id,
            content="report block",
            source_url=f"report://{t_fresh.id}",
            score=0.9,
            is_report=True,
        ),
    ]

    out = await filter_fresh_hits(hits, db)
    out_contents = {h.content for h in out}
    assert "stale chunk" not in out_contents  # 所属报告标 stale → 剔除
    assert "aged chunk" not in out_contents  # 100 天 > 60 → 剔除
    assert "fresh chunk" in out_contents  # 10 天 + 非 stale → 保留
    assert "ghost chunk" in out_contents  # 查不到 report → 保守保留
    assert "report block" in out_contents  # 报告块不过滤
    assert len(out) == 3
