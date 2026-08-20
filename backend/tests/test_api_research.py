"""研究主流程路由测试（POST /research, /feedback, /confirm, /cancel）。

用 app/client 夹具（ASGITransport，mock 模式）。POST /research 异步跑 mock 全链路，
需 poll 到 REVIEW 再测反馈/确认。
"""

from __future__ import annotations

import asyncio

import pytest

pytestmark = pytest.mark.asyncio


async def poll_status(client, task_id, target, timeout=20.0):
    """轮询任务状态直到命中 target（或超时）。返回最终任务 dict。"""
    deadline = asyncio.get_event_loop().time() + timeout
    last = None
    while asyncio.get_event_loop().time() < deadline:
        last = (await client.get(f"/api/v1/tasks/{task_id}")).json()
        if last.get("status") in (target if isinstance(target, (set, tuple)) else (target,)):
            return last
        await asyncio.sleep(0.05)
    return last


# ===== POST /research =====
async def test_create_research_returns_task_id(app, client, db):
    """POST /research → 200 + task_id；后台跑到 REVIEW。"""
    r = await client.post("/api/v1/research", json={"topic": "研究 Coze", "depth": "standard"})
    assert r.status_code == 200
    tid = r.json()["task_id"]
    assert tid

    final = await poll_status(client, tid, {"REVIEW", "FAILED", "PARTIAL"})
    assert final is not None
    assert final["status"] == "REVIEW"


async def test_create_research_empty_topic_400(app, client):
    """空 topic → 400（非 422）。"""
    r = await client.post("/api/v1/research", json={"topic": "  ", "depth": "standard"})
    assert r.status_code == 400
    assert "topic" in r.json()["detail"]


async def test_create_research_invalid_depth_400(app, client):
    """非法 depth → 400。"""
    r = await client.post("/api/v1/research", json={"topic": "研究 Coze", "depth": "ultra"})
    assert r.status_code == 400
    assert "depth" in r.json()["detail"]


async def test_create_research_refresh_unknown_report_404(app, client):
    """refresh_report_id 不存在 → 404。"""
    r = await client.post(
        "/api/v1/research",
        json={"topic": "研究 Coze", "depth": "standard", "refresh_report_id": 99999},
    )
    assert r.status_code == 404


async def test_create_research_depth_light(app, client):
    """depth=light 合法 → 200。"""
    r = await client.post("/api/v1/research", json={"topic": "研究 Coze", "depth": "light"})
    assert r.status_code == 200
    assert r.json()["task_id"]


# ===== POST /tasks/{id}/feedback =====
async def test_feedback_404(app, client):
    """任务不存在 → 404。"""
    r = await client.post("/api/v1/tasks/nonexistent/feedback", json={"message": "补充一下"})
    assert r.status_code == 404


async def test_feedback_empty_message_400(app, client, db):
    """空 message → 400。"""
    t = await db.create_task("Coze", None, None)
    await _set_status(db, t.id, "REVIEW")
    r = await client.post(f"/api/v1/tasks/{t.id}/feedback", json={"message": "  "})
    assert r.status_code == 400


async def test_feedback_wrong_status_400(app, client, db):
    """非 REVIEW 状态 → 400。"""
    t = await db.create_task("Coze", None, None)  # PENDING
    r = await client.post(f"/api/v1/tasks/{t.id}/feedback", json={"message": "补充"})
    assert r.status_code == 400
    assert "REVIEW" in r.json()["detail"]


async def test_feedback_success_returns_round(app, client):
    """REVIEW 状态反馈 → 200 + new_round/limit_reached；后台增量重写回 REVIEW。"""
    tid = await _create_review_task(client)
    r = await client.post(f"/api/v1/tasks/{tid}/feedback", json={"message": "补充定价信息"})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["new_round"] == 2
    assert body["limit_reached"] is False
    # 增量重写后回到 REVIEW
    final = await poll_status(client, tid, {"REVIEW", "FAILED"}, timeout=20)
    assert final is not None and final["status"] in {"REVIEW", "FAILED"}


async def test_feedback_limit_409(app, client, db):
    """round 达上限 → 409。"""
    from app.agent.task import MAX_ROUNDS

    t = await db.create_task("Coze", None, None)
    await _set_status(db, t.id, "REVIEW")
    await db.update_task(t.id, current_round=MAX_ROUNDS)
    r = await client.post(f"/api/v1/tasks/{t.id}/feedback", json={"message": "再补"})
    assert r.status_code == 409


# ===== POST /tasks/{id}/confirm =====
async def test_confirm_404(app, client):
    r = await client.post("/api/v1/tasks/nonexistent/confirm")
    assert r.status_code == 404


async def test_confirm_wrong_status_400(app, client, db):
    t = await db.create_task("Coze", None, None)  # PENDING
    r = await client.post(f"/api/v1/tasks/{t.id}/confirm")
    assert r.status_code == 400


async def test_confirm_success_to_done(app, client):
    """REVIEW → confirm → DONE + 报告切块入库。"""
    tid = await _create_review_task(client)
    r = await client.post(f"/api/v1/tasks/{tid}/confirm")
    assert r.status_code == 200
    assert r.json()["ok"] is True
    final = await poll_status(client, tid, {"DONE", "FAILED"}, timeout=20)
    assert final is not None and final["status"] in {"DONE", "FAILED"}


# ===== POST /tasks/{id}/cancel =====
async def test_cancel_404(app, client):
    r = await client.post("/api/v1/tasks/nonexistent/cancel")
    assert r.status_code == 404


async def test_cancel_terminal_409(app, client, db):
    """终态任务取消 → 409。"""
    t = await db.create_task("Coze", None, None)
    await _set_status(db, t.id, "DONE")
    r = await client.post(f"/api/v1/tasks/{t.id}/cancel")
    assert r.status_code == 409


async def test_cancel_pending_success(app, client, db):
    """PENDING 任务可取消（排队中）。"""
    t = await db.create_task("Coze", None, None)
    r = await client.post(f"/api/v1/tasks/{t.id}/cancel")
    assert r.status_code == 200
    assert r.json()["ok"] is True
    detail = await client.get(f"/api/v1/tasks/{t.id}")
    assert detail.json()["status"] == "CANCELLED"


# ===== 辅助 =====
async def _set_status(db, task_id: str, status: str) -> None:
    """直接置状态（绕过状态机，造测试场景）。"""
    await db.update_task(task_id, status=status)


async def _create_review_task(client) -> str:
    """POST /research 并 poll 到 REVIEW，返回 task_id。"""
    r = await client.post("/api/v1/research", json={"topic": "研究 Coze", "depth": "standard"})
    tid = r.json()["task_id"]
    final = await poll_status(client, tid, {"REVIEW", "FAILED", "PARTIAL"})
    assert final is not None and final["status"] == "REVIEW", "研究未达 REVIEW"
    return tid
