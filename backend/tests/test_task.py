"""任务状态机测试。"""

from __future__ import annotations

import pytest
from app.agent.task import MAX_ROUNDS, TRANSITIONS, TaskManager, TaskStateError
from app.agent.task import TaskStatus as S

# 起始 → 完整正常链 → DONE
_NORMAL_CHAIN = [
    S.INTENT,
    S.KNOWLEDGE,
    S.PLANNED,
    S.SEARCHING,
    S.JUDGING,
    S.WRITING,
    S.REVIEW,
    S.CONFIRMED,
    S.DONE,
]


async def _make_task(tm: TaskManager) -> object:
    return await tm.create("研究 Coze", "Coze", "AI", "standard", 8, 20)


async def test_create_task(db):
    tm = TaskManager(db)
    t = await _make_task(tm)
    assert t.status == "PENDING"
    assert t.search_budget == 8
    assert t.max_steps == 20
    assert t.current_round == 1


async def test_legal_full_chain(db):
    """合法转换：PENDING → ... → DONE。"""
    tm = TaskManager(db)
    t = await _make_task(tm)
    for ns in _NORMAL_CHAIN:
        t = await tm.transition(t.id, ns)
    assert t.status == "DONE"


async def test_illegal_transition_blocked(db):
    """非法转换抛 TaskStateError（PENDING → SEARCHING 不在表中）。"""
    tm = TaskManager(db)
    t = await _make_task(tm)
    with pytest.raises(TaskStateError):
        await tm.transition(t.id, S.SEARCHING)


async def test_done_is_terminal(db):
    """终态不可再转。"""
    tm = TaskManager(db)
    t = await _make_task(tm)
    for ns in _NORMAL_CHAIN:
        t = await tm.transition(t.id, ns)
    assert t.status == "DONE"
    with pytest.raises(TaskStateError):
        await tm.transition(t.id, S.SEARCHING)


async def test_all_terminal_empty(db):
    """终态的 TRANSITIONS 值为空集。"""
    for s in (S.DONE, S.FAILED, S.PARTIAL, S.CANCELLED):
        assert TRANSITIONS[s] == set()


async def test_cancel_from_in_progress(db):
    """进行中状态可 CANCELLED（US-11）。"""
    tm = TaskManager(db)
    t = await _make_task(tm)
    t = await tm.transition(t.id, S.INTENT)
    t = await tm.transition(t.id, S.CANCELLED)
    assert t.status == "CANCELLED"


async def test_round_increment_limit(db):
    """round 上限 3：到 3 后 limit_reached=True，不再增。"""
    tm = TaskManager(db)
    t = await _make_task(tm)
    r1, lim1 = await tm.round_increment(t.id)
    assert r1 == 2 and not lim1
    r2, lim2 = await tm.round_increment(t.id)
    assert r2 == 3 and lim2
    r3, lim3 = await tm.round_increment(t.id)
    assert r3 == MAX_ROUNDS and lim3  # 已达上限


async def test_fail_records_error_code(db):
    """fail 置 FAILED 并记录 error_code 到 notes。"""
    tm = TaskManager(db)
    t = await _make_task(tm)
    t = await tm.fail(t.id, "search_error", "搜索失败")
    assert t.status == "FAILED"
    notes = await db.get_notes(t.id)
    assert any("search_error" in n.content for n in notes)


async def test_transition_not_found(db):
    """任务不存在抛 TaskStateError。"""
    tm = TaskManager(db)
    with pytest.raises(TaskStateError):
        await tm.transition("nonexistent", S.INTENT)


async def test_fail_not_found(db):
    tm = TaskManager(db)
    with pytest.raises(TaskStateError):
        await tm.fail("nonexistent", "x", "y")


async def test_awaiting_input_back_to_intent(db):
    """AWAITING_INPUT → INTENT（用户补充后回 INTENT，US-04）。"""
    tm = TaskManager(db)
    t = await _make_task(tm)
    t = await tm.transition(t.id, S.INTENT)
    t = await tm.transition(t.id, S.AWAITING_INPUT)
    t = await tm.transition(t.id, S.INTENT)
    assert t.status == "INTENT"


async def test_review_feedback_to_searching(db):
    """REVIEW → SEARCHING（feedback 增量，round+1）。"""
    tm = TaskManager(db)
    t = await _make_task(tm)
    t = await tm.transition(t.id, S.INTENT)
    t = await tm.transition(t.id, S.KNOWLEDGE)
    t = await tm.transition(t.id, S.PLANNED)
    t = await tm.transition(t.id, S.SEARCHING)
    t = await tm.transition(t.id, S.JUDGING)
    t = await tm.transition(t.id, S.WRITING)
    t = await tm.transition(t.id, S.REVIEW)
    t = await tm.transition(t.id, S.SEARCHING)  # feedback 回搜索
    assert t.status == "SEARCHING"
