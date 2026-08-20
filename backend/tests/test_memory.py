"""工作记忆测试。"""

from __future__ import annotations

from app.agent.memory import Memory

_NOTE_MAX = 500
_SUMMARY_LIMIT = 20


async def test_already_fetched(db):
    """已抓 URL 返回 True。"""
    await db.insert_source("t1", "https://coze.cn", "Coze")
    mem = Memory("t1", db)
    assert await mem.already_fetched("https://coze.cn")
    assert not await mem.already_fetched("https://other.com")


async def test_already_searched(db):
    """已搜关键词返回 True。"""
    mem = Memory("t1", db)
    assert not await mem.already_searched("Coze 评测")
    await mem.mark_searched("Coze 评测")
    assert await mem.already_searched("Coze 评测")
    assert not await mem.already_searched("Dify 评测")


async def test_get_summary_contains_notes(db):
    """摘要包含已查关键词。"""
    mem = Memory("t1", db)
    await mem.mark_searched("Coze 评测")
    s = await mem.get_summary()
    assert "Coze 评测" in s


async def test_note_truncated(db):
    """note 文本截断 500。"""
    mem = Memory("t1", db)
    await mem.add_note("x" * 600)
    notes = await db.get_notes("t1")
    assert len(notes[0].content) == _NOTE_MAX


async def test_summary_only_recent_20(db):
    """get_summary 取最近 20 条。"""
    mem = Memory("t1", db)
    for i in range(_SUMMARY_LIMIT + 5):
        await mem.add_note(f"note{i}")
    s = await mem.get_summary()
    assert "note24" in s  # 最后一条
    assert "note0" not in s  # 超出 20 条被截断


async def test_add_note_via_memory(db):
    """add_note 写入 db.notes。"""
    mem = Memory("t1", db)
    await mem.add_note("中间结论：Coze 是 AI 平台")
    notes = await db.get_notes("t1")
    assert any("中间结论" in n.content for n in notes)
