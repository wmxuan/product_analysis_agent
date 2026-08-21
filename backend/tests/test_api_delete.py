"""DELETE /tasks/{id} 软删除测试（任务列表 / 知识库统一端点）。

覆盖：
- 404 不存在
- 软删后任务列表不再返回（行仍在，deleted=1）
- 已删任务再 DELETE 幂等返回 ok
- 软删后知识库列表 + 语义搜索均不再命中（db 级）
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.asyncio


# ===== API 级 =====
async def test_delete_task_404(app, client):
    """不存在的任务 → 404。"""
    r = await client.delete("/api/v1/tasks/nonexistent")
    assert r.status_code == 404


async def test_delete_removes_from_list(app, client, db):
    """软删后任务列表不再返回；行仍在（deleted=1，可恢复）。"""
    t = await db.create_task("Coze", None, None)
    r = await client.delete(f"/api/v1/tasks/{t.id}")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["deleted"] is True

    # 任务列表（含 DONE）不再含该任务
    tasks = await db.list_tasks(limit=1000, exclude_done=False)
    assert not any(tk.id == t.id for tk in tasks)

    # 但行仍在 → get_task 可查，deleted=1
    still = await db.get_task(t.id)
    assert still is not None
    assert still.deleted == 1


async def test_delete_idempotent(app, client, db):
    """已删任务再 DELETE → 200 ok（幂等，不 404）。"""
    t = await db.create_task("Coze", None, None)
    r1 = await client.delete(f"/api/v1/tasks/{t.id}")
    assert r1.status_code == 200
    r2 = await client.delete(f"/api/v1/tasks/{t.id}")
    assert r2.status_code == 200
    assert r2.json()["ok"] is True


# ===== DB 级：知识库 + 搜索排除 =====
async def test_soft_delete_excludes_from_knowledge_and_search(db):
    """DONE + confirmed 报告 + 已确认块：软删后知识库列表与语义搜索都不再命中。"""
    from app.models import Chunk, Report

    t = await db.create_task(topic="Coze", entity=None, category=None)
    await db.update_task(t.id, status="DONE")
    # confirmed 报告
    await db.upsert_report(Report(task_id=t.id, sections=[], coverage={}))
    await db.update_report_status(t.id, "confirmed")
    # 来源 + 块 + 确认
    s = await db.insert_source(t.id, "http://x.example/coze", "Coze")
    assert s is not None
    await db.insert_chunks(
        [
            Chunk(
                task_id=t.id,
                source_id=s.id,
                content="KB-A",
                embedding=[1.0, 0.0],
                source_url=s.url,
            )
        ]
    )
    await db.mark_confirmed(t.id)

    # 删前：知识库 + 搜索命中
    reps = await db.list_confirmed_reports()
    assert any(r["task_id"] == t.id for r in reps)
    hits = await db.search_knowledge([1.0, 0.0], top_k=5)
    assert any(h.task_id == t.id for h in hits)

    # 软删
    ok = await db.soft_delete_task(t.id)
    assert ok is True

    # 删后：知识库 + 搜索 + 任务列表均不见
    reps = await db.list_confirmed_reports()
    assert not any(r["task_id"] == t.id for r in reps)
    hits = await db.search_knowledge([1.0, 0.0], top_k=5)
    assert not any(h.task_id == t.id for h in hits)
    tasks = await db.list_tasks(limit=1000, exclude_done=False)
    assert not any(tk.id == t.id for tk in tasks)

    # 再删 → False（幂等）
    assert await db.soft_delete_task(t.id) is False
