"""搜索规划测试（fake LLM）。"""

from __future__ import annotations

import pytest
from app.agent.planner import Plan, PlanError, build_plan
from app.infra.llm import LLMError


async def test_plan_normal(fake_llm):
    """正常生成关键词，含 entity。"""
    fake_llm.enqueue(Plan, Plan(keywords=["Coze 评测", "Coze 定价", "Coze 功能"]))
    p = await build_plan("Coze", "AI", "standard", llm=fake_llm)
    assert len(p.keywords) >= 3
    assert any("Coze" in k for k in p.keywords)


async def test_plan_empty_fallback(fake_llm):
    """LLM 返回空 → 兜底模板（含 entity）。"""
    fake_llm.enqueue(Plan, Plan(keywords=[]))
    p = await build_plan("Coze", "AI", "standard", llm=fake_llm)
    assert len(p.keywords) >= 3
    assert all("Coze" in k for k in p.keywords)


async def test_plan_gaps_in_prompt(fake_llm):
    """gaps 传入时 prompt 含缺口领域。"""
    fake_llm.enqueue(Plan, Plan(keywords=["Coze 定价对比"]))
    await build_plan("Coze", "AI", "standard", gaps=["定价"], llm=fake_llm)
    assert "定价" in fake_llm.calls[0]["prompt"]


async def test_plan_filter_short(fake_llm):
    """过滤 <3 字符的关键词。"""
    fake_llm.enqueue(Plan, Plan(keywords=["ab", "Coze 评测", "x"]))
    p = await build_plan("Coze", "AI", "standard", llm=fake_llm)
    assert all(len(k) >= 3 for k in p.keywords)


async def test_plan_dedup(fake_llm):
    """去重。"""
    fake_llm.enqueue(Plan, Plan(keywords=["Coze 评测", "Coze 评测", "Coze 定价"]))
    p = await build_plan("Coze", "AI", "standard", llm=fake_llm)
    assert len(p.keywords) == 2


async def test_plan_max_six(fake_llm):
    """关键词 ≤6。"""
    fake_llm.enqueue(Plan, Plan(keywords=[f"Coze 关键词{i}" for i in range(10)]))
    p = await build_plan("Coze", "AI", "deep", llm=fake_llm)
    assert len(p.keywords) <= 6


async def test_plan_llm_error(fake_llm):
    """LLM 失败抛 PlanError。"""
    fake_llm.set_raise(LLMError("fail", "rate_limit"))
    with pytest.raises(PlanError) as ei:
        await build_plan("Coze", "AI", "standard", llm=fake_llm)
    assert ei.value.error_code == "rate_limit"
