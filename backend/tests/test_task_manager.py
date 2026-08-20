"""API 异步任务编排器（TaskManager）测试。

TaskManager 把 executor.run_task / apply_feedback / confirm_task 挂到后台 asyncio.Task，
经 SSESink 把事件广播到 TaskBroker。mock 模式下全链路可跑通。

注意：本测试直接构造 TaskManager（不经 app 夹具），故需在测试结束前 await 后台
asyncio.Task，避免 db 夹具关闭连接后后台任务报 no active connection。
"""

from __future__ import annotations

import asyncio

import pytest
from app.agent.task import TaskManager as AgentTaskManager
from app.agent.task import TaskStatus
from app.api.sse import TaskBroker
from app.api.task_manager import TaskManager

pytestmark = pytest.mark.asyncio


async def _drain(tm_api: TaskManager) -> None:
    """等待所有后台任务完成（防 db 关闭后报错）。"""
    for _ in range(400):  # ≤20s
        if tm_api.active_count() == 0:
            break
        await asyncio.sleep(0.05)


async def _poll_status(tm: AgentTaskManager, task_id: str, target, timeout=20.0):
    """轮询任务状态直到命中 target（或超时）。"""
    deadline = asyncio.get_event_loop().time() + timeout
    last = None
    while asyncio.get_event_loop().time() < deadline:
        last = await tm.get(task_id)
        if last and last.status in (target if isinstance(target, (set, tuple)) else (target,)):
            return last
        await asyncio.sleep(0.05)
    return last


async def test_submit_research_runs_pipeline_and_publishes_events(mock_settings, db):
    """submit_research 后台跑 mock 全链路 → REVIEW；事件经 broker 广播。"""
    broker = TaskBroker()
    tm_api = TaskManager(broker, asyncio.Semaphore(2), db)
    atm = AgentTaskManager(db)
    t = await atm.create("研究 Coze", None, None, "standard", budget=8, max_steps=10)

    await tm_api.submit_research(t.id)
    final = await _poll_status(atm, t.id, {"REVIEW", "FAILED", "PARTIAL"})
    assert final is not None
    assert final.status == "REVIEW"
    await _drain(tm_api)

    # broker 收到状态事件 + report_ready（executor 到 REVIEW 时发 report_ready 而非 status:REVIEW）
    history = broker.history(t.id)
    states = [e.get("state") for e in history if e.get("type") == "status"]
    assert "INTENT" in states
    assert "KNOWLEDGE" in states
    assert "WRITING" in states
    assert any(e.get("type") == "report_ready" for e in history)


async def test_submit_research_concurrency_limit(mock_settings, db):
    """并发槽=1：两个任务串行（不并发），最终都 REVIEW。"""
    broker = TaskBroker()
    tm_api = TaskManager(broker, asyncio.Semaphore(1), db)
    atm = AgentTaskManager(db)
    t1 = await atm.create("研究 Coze", None, None, "standard", budget=4, max_steps=6)
    t2 = await atm.create("研究 Dify", None, None, "standard", budget=4, max_steps=6)

    await tm_api.submit_research(t1.id)
    await tm_api.submit_research(t2.id)

    f1 = await _poll_status(atm, t1.id, {"REVIEW", "FAILED"})
    f2 = await _poll_status(atm, t2.id, {"REVIEW", "FAILED"})
    assert f1.status == "REVIEW"
    assert f2.status == "REVIEW"
    await _drain(tm_api)


async def test_submit_cancel_sets_cancelled_and_broadcasts(mock_settings, db):
    """submit_cancel → 状态 CANCELLED + 广播 status:CANCELLED 事件。"""
    broker = TaskBroker()
    tm_api = TaskManager(broker, asyncio.Semaphore(2), db)
    atm = AgentTaskManager(db)
    t = await atm.create("研究 Coze", None, None, "standard", budget=4, max_steps=6)

    await tm_api.submit_cancel(t.id)

    final = await atm.get(t.id)
    assert final.status == "CANCELLED"
    states = [e.get("state") for e in broker.history(t.id) if e.get("type") == "status"]
    assert "CANCELLED" in states


async def test_on_startup_marks_in_progress_as_interrupted(mock_settings, db):
    """重启恢复：进行中状态标 FAILED(interrupted)；REVIEW/DONE 等终态保留。"""
    atm = AgentTaskManager(db)
    # 进行中任务（INTENT）
    t_prog = await atm.create("研究 A", "A", None, "standard", budget=4, max_steps=6)
    await atm.transition(t_prog.id, TaskStatus.INTENT)
    # REVIEW 任务（保留）
    t_review = await atm.create("研究 B", "B", None, "standard", budget=4, max_steps=6)
    for ns in (
        TaskStatus.INTENT,
        TaskStatus.KNOWLEDGE,
        TaskStatus.FRESHNESS,
        TaskStatus.PLANNED,
        TaskStatus.SEARCHING,
        TaskStatus.JUDGING,
        TaskStatus.WRITING,
        TaskStatus.REVIEW,
    ):
        await atm.transition(t_review.id, ns)
    # DONE 任务（保留）
    t_done = await atm.create("研究 C", "C", None, "standard", budget=4, max_steps=6)
    for ns in (
        TaskStatus.INTENT,
        TaskStatus.KNOWLEDGE,
        TaskStatus.FRESHNESS,
        TaskStatus.PLANNED,
        TaskStatus.SEARCHING,
        TaskStatus.JUDGING,
        TaskStatus.WRITING,
        TaskStatus.REVIEW,
        TaskStatus.CONFIRMED,
        TaskStatus.DONE,
    ):
        await atm.transition(t_done.id, ns)

    broker = TaskBroker()
    tm_api = TaskManager(broker, asyncio.Semaphore(2), db)
    await tm_api.on_startup()

    p = await atm.get(t_prog.id)
    assert p.status == "FAILED"
    notes = await db.get_notes(t_prog.id)
    assert any("interrupted" in n.content for n in notes)

    r = await atm.get(t_review.id)
    assert r.status == "REVIEW"  # 保留
    d = await atm.get(t_done.id)
    assert d.status == "DONE"  # 终态不动


async def test_active_count_tracks_running(mock_settings, db):
    """active_count 反映未完成后台任务数。"""
    broker = TaskBroker()
    tm_api = TaskManager(broker, asyncio.Semaphore(1), db)
    atm = AgentTaskManager(db)
    t = await atm.create("研究 Coze", None, None, "standard", budget=4, max_steps=6)

    await tm_api.submit_research(t.id)
    assert tm_api.active_count() >= 1  # 刚提交有活跃任务

    await _poll_status(atm, t.id, {"REVIEW", "FAILED", "PARTIAL"})
    await _drain(tm_api)
    assert tm_api.active_count() == 0


async def test_track_cancels_old_task_on_resubmit(mock_settings, db):
    """同 task_id 新提交会取消旧的后台 asyncio.Task。"""
    broker = TaskBroker()
    tm_api = TaskManager(broker, asyncio.Semaphore(1), db)
    atm = AgentTaskManager(db)
    t = await atm.create("研究 Coze", None, None, "standard", budget=8, max_steps=10)

    await tm_api.submit_research(t.id)
    first = tm_api._tasks.get(t.id)
    assert first is not None
    # 再次提交同 task_id：旧的应被 cancel
    await tm_api.submit_research(t.id)
    second = tm_api._tasks.get(t.id)
    assert second is not None
    assert first is not second
    # 等 first 的取消真正完成（cancel 是异步的，需让出控制权）
    try:
        await first
    except BaseException:  # noqa: BLE001 - CancelledError / db 中断
        pass
    assert first.done()

    # 等第二个完成，避免 db 关闭后报错
    await _poll_status(atm, t.id, {"REVIEW", "FAILED", "PARTIAL", "CANCELLED"})
    await _drain(tm_api)
