"""引用质检测试。"""

from __future__ import annotations

from app.agent import qc


def test_validate_source_urls():
    """纯函数：返回不在 sources 集合的 URL。"""
    invalid = qc.validate_source_urls(["a.com", "b.com", "c.com"], ["a.com", "c.com"])
    assert invalid == ["b.com"]


def test_validate_source_urls_empty():
    assert qc.validate_source_urls([], ["a.com"]) == []
    assert qc.validate_source_urls(["a.com"], []) == ["a.com"]


async def test_check_citations_empty_sections(db):
    """sections 为空返回 ok=False。"""
    r = await qc.check_citations([], db)
    assert not r.ok
    assert r.total_assertions == 0


async def test_check_citations_with_and_without_source(db):
    """区分有/无来源断言（llm=None，整节 1 断言）。"""
    await db.insert_source("t1", "https://coze.cn", "Coze")
    sections = [
        {"content": "Coze 是 AI 平台。", "citations": ["https://coze.cn"]},
        {"content": "Coze 按量付费。", "citations": []},
    ]
    r = await qc.check_citations(sections, db, llm=None, task_id="t1")
    assert r.total_assertions == 2
    assert r.no_source_assertions == 1
    assert r.hallucination_rate == 0.5
    assert not r.ok  # 0.5 > 0.05 阈值


async def test_check_citations_all_sourced(db):
    """全部有有效引用 → ok=True。"""
    await db.insert_source("t1", "https://coze.cn", "Coze")
    sections = [{"content": "Coze 是 AI。", "citations": ["https://coze.cn"]}]
    r = await qc.check_citations(sections, db, llm=None, task_id="t1")
    assert r.no_source_assertions == 0
    assert r.ok


async def test_check_citations_invalid_url_recorded(db):
    """无效 URL 记入 citation_issues。"""
    await db.insert_source("t1", "https://coze.cn", "Coze")
    sections = [{"content": "x", "citations": ["https://invalid.com"]}]
    r = await qc.check_citations(sections, db, llm=None, task_id="t1")
    assert "https://invalid.com" in r.citation_issues


async def test_check_citations_no_task_id_skips_url_check(db):
    """无 task_id 不查 sources，所有 citations 视为无来源（保守）。"""
    sections = [{"content": "x", "citations": ["https://coze.cn"]}]
    r = await qc.check_citations(sections, db, llm=None, task_id=None)
    # 无 task_id → sources 为空 → has_valid_ref=False → 无来源
    assert r.no_source_assertions == 1


async def test_check_citations_stats_reusable(db):
    """统计数字可供 M6 评测复用（total/no_source/rate 一致）。"""
    await db.insert_source("t1", "https://coze.cn", "Coze")
    sections = [
        {"content": "断言一", "citations": ["https://coze.cn"]},
        {"content": "断言二", "citations": []},
        {"content": "断言三", "citations": []},
    ]
    r = await qc.check_citations(sections, db, llm=None, task_id="t1")
    assert r.total_assertions == 3
    assert r.no_source_assertions == 2
    assert abs(r.hallucination_rate - 2 / 3) < 1e-6
    # 评测可复用字段（类访问 model_fields，避免实例 deprecation）
    assert "total_assertions" in type(r).model_fields
    assert "hallucination_rate" in type(r).model_fields
