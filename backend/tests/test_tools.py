"""工具注册表测试。"""

from __future__ import annotations

import pytest
from app.agent import tools


async def test_web_search_mock(mock_settings, mock_search):
    """web_search 返回固定结果。"""
    tools.set_dependencies(search=mock_search)
    r = await tools.web_search("Coze")
    assert r.ok
    assert r.data["count"] > 0
    assert "results" in r.data


async def test_web_fetch_mock(mock_settings):
    """mock 模式 web_fetch 返回固定正文。"""
    r = await tools.web_fetch("https://www.coze.cn")
    assert r.ok
    assert r.data["text"]


async def test_db_upsert_and_search_current_loop(db, mock_emb):
    """db_upsert → db_search(current) 闭环检索。"""
    tools.set_dependencies(db=db, embedding=mock_emb)
    up = await tools.db_upsert("t1", "Coze 是 AI 平台。定价按量。", "https://coze.cn")
    assert up.ok
    assert up.data["chunks"] > 0
    assert up.data["total"] > 0
    ds = await tools.db_search("t1", "Coze", scope="current")
    assert ds.ok
    assert len(ds.data["hits"]) > 0


async def test_db_search_knowledge_scope(db, mock_emb):
    """db_search knowledge scope 调用不崩（exclude_task=task_id，可能空）。"""
    tools.set_dependencies(db=db, embedding=mock_emb)
    await tools.db_upsert("t1", "Coze AI 平台", "https://coze.cn")
    r = await tools.db_search("t1", "Coze", scope="knowledge")
    assert r.ok
    assert r.data["scope"] == "knowledge"


async def test_note_add(db):
    """note_add 写入 db.notes。"""
    tools.set_dependencies(db=db)
    r = await tools.note_add("t1", "已查 Coze 定价")
    assert r.ok
    notes = await db.get_notes("t1")
    assert any("Coze 定价" in n.content for n in notes)


async def test_report_write_and_upsert(db):
    """report_write 写入 draft，可再读出。"""
    tools.set_dependencies(db=db)
    r = await tools.report_write("t1", 0, "定位", "Coze 是 AI 平台。", ["https://coze.cn"])
    assert r.ok
    report = await db.get_report("t1")
    assert report is not None
    assert report.sections[0]["title"] == "定位"
    assert report.sections[0]["citations"] == ["https://coze.cn"]


async def test_report_write_version_increment(db):
    """多次 report_write 触发 version 递增。"""
    tools.set_dependencies(db=db)
    await tools.report_write("t1", 0, "定位", "内容1", [])
    await tools.report_write("t1", 1, "定价", "内容2", [])
    report = await db.get_report("t1")
    assert report.version == 2  # 第二次 upsert → version+1


async def test_db_upsert_empty_embedding_skipped(db):
    """embedding 返回空向量 → 块跳过，chunks=0。"""

    class BadEmb:
        async def embed(self, texts, batch_size=50):
            return [[] for _ in texts]

        async def embed_one(self, text):
            return []

    tools.set_dependencies(db=db, embedding=BadEmb())
    r = await tools.db_upsert("t1", "内容", "https://coze.cn")
    assert r.ok
    assert r.data["chunks"] == 0


def test_tool_registry_has_six():
    """TOOL_REGISTRY 含 6 项。"""
    assert len(tools.TOOL_REGISTRY) == 6
    expected = {"web_search", "web_fetch", "db_upsert", "db_search", "note_add", "report_write"}
    assert set(tools.TOOL_REGISTRY) == expected


def test_tool_specs_have_description():
    """每个 ToolSpec 描述完整。"""
    for name, spec in tools.TOOL_REGISTRY.items():
        assert spec.description, f"{name} 缺描述"
        assert spec.parameters, f"{name} 缺参数描述"


def test_get_tool_returns_callable():
    """get_tool 按 name 返回可调用函数。"""
    for name in tools.TOOL_REGISTRY:
        fn = tools.get_tool(name)
        assert callable(fn)


def test_get_tool_unknown_raises():
    with pytest.raises(KeyError):
        tools.get_tool("nonexistent")
