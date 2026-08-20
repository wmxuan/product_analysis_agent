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
    """报告块命中 + 年龄 0 + 波动低 → reuse。"""
    other = await db.create_task("旧 Coze", "Coze", "AI", "standard")
    await _make_report(db, other.id, _iso(0), volatility="low")
    hit = KnowledgeHit(
        task_id=other.id,
        content="Coze 报告",
        source_url=f"report://{other.id}",
        score=0.9,
        is_report=True,
    )
    d = await evaluate([hit], db, None)
    assert d.strategy == "reuse"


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
