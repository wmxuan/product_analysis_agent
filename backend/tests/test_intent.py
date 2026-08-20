"""意图识别测试（fake LLM 注入，精确控制返回）。"""

from __future__ import annotations

import pytest
from app.agent.intent import Intent, IntentError, parse_intent
from app.infra.llm import LLMError


async def test_intent_normal(fake_llm):
    """正常输入返回 Intent，need_input=False。"""
    fake_llm.enqueue(Intent, Intent(entity="Coze", category="AI 平台", depth="standard"))
    r = await parse_intent("帮我研究 Coze", fake_llm)
    assert not r.need_input
    assert r.intent.entity == "Coze"
    assert r.intent.category == "AI 平台"


async def test_intent_missing_entity(fake_llm):
    """entity 空 → need_input=True，missing_fields 含 entity。"""
    fake_llm.enqueue(Intent, Intent(entity="", category="AI", depth="standard"))
    r = await parse_intent("帮我研究", fake_llm)
    assert r.need_input
    assert "entity" in r.missing_fields


async def test_intent_empty_input(fake_llm):
    """空输入不调 LLM，直接 need_input。"""
    r = await parse_intent("", fake_llm)
    assert r.need_input
    assert "entity" in r.missing_fields
    assert len(fake_llm.calls) == 0


async def test_intent_depth_light(fake_llm):
    """深度词识别：快速/概览 → light（正则覆盖 LLM）。"""
    fake_llm.enqueue(Intent, Intent(entity="Coze", category="AI", depth="standard"))
    r = await parse_intent("快速概览一下 Coze", fake_llm)
    assert r.intent.depth == "light"


async def test_intent_depth_deep(fake_llm):
    """深度词识别：深度/尽调 → deep。"""
    fake_llm.enqueue(Intent, Intent(entity="Coze", category="AI", depth="standard"))
    r = await parse_intent("深度尽调 Coze", fake_llm)
    assert r.intent.depth == "deep"


async def test_intent_category_default(fake_llm):
    """category 空不阻塞，默认「一般产品」。"""
    fake_llm.enqueue(Intent, Intent(entity="Coze", category="", depth="standard"))
    r = await parse_intent("研究 Coze", fake_llm)
    assert not r.need_input
    assert r.intent.category == "一般产品"


async def test_intent_llm_error(fake_llm):
    """LLM 失败抛 IntentError，透传 error_code。"""
    fake_llm.set_raise(LLMError("network down", "network"))
    with pytest.raises(IntentError) as ei:
        await parse_intent("研究 Coze", fake_llm)
    assert ei.value.error_code == "network"


async def test_intent_prompt_has_multi_subject_hint(fake_llm):
    """多主体提示在 system prompt（v1 取第一个）。"""
    fake_llm.enqueue(Intent, Intent(entity="Coze", category="AI", depth="standard"))
    await parse_intent("对比 Coze 和 Dify", fake_llm)
    assert "取第一个" in fake_llm.calls[0]["system"]
