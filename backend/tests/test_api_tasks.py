"""任务查询路由测试（GET /tasks, /tasks/{id}, /tasks/{id}/report, /tasks/{id}/feedbacks）。"""

from __future__ import annotations

import asyncio

import pytest

pytestmark = pytest.mark.asyncio


async def poll_status(client, task_id, target, timeout=20.0):
    """轮询任务状态直到命中 target（或超时）。"""
    deadline = asyncio.get_event_loop().time() + timeout
    last = None
    while asyncio.get_event_loop().time() < deadline:
        last = (await client.get(f"/api/v1/tasks/{task_id}")).json()
        if last.get("status") in (target if isinstance(target, (set, tuple)) else (target,)):
            return last
        await asyncio.sleep(0.05)
    return last


# ===== GET /tasks =====
async def test_list_tasks_empty(app, client, db):
    """无任务 → tasks 空列表。"""
    r = await client.get("/api/v1/tasks")
    assert r.status_code == 200
    assert r.json() == {"tasks": []}


async def test_list_tasks_returns_created(app, client, db):
    """创建后列表含该任务（倒序）。"""
    await db.create_task("研究 Coze", None, None)
    await db.create_task("研究 Dify", None, None)
    r = await client.get("/api/v1/tasks")
    assert r.status_code == 200
    topics = [t["topic"] for t in r.json()["tasks"]]
    assert "研究 Coze" in topics
    assert "研究 Dify" in topics
    # 倒序：Dify 应在 Coze 之前
    assert topics.index("研究 Dify") < topics.index("研究 Coze")


async def test_list_tasks_limit(app, client, db):
    """limit 参数生效。"""
    for i in range(3):
        await db.create_task(f"研究{i}", None, None)
    r = await client.get("/api/v1/tasks?limit=2")
    assert len(r.json()["tasks"]) == 2


# ===== GET /tasks/{id} =====
async def test_get_task_404(app, client):
    r = await client.get("/api/v1/tasks/nonexistent")
    assert r.status_code == 404


async def test_get_task_detail(app, client, db):
    """详情含 search_budget/searches_done/remaining 等投影。"""
    t = await db.create_task("研究 Coze", None, None, depth="standard")
    await db.update_task(t.id, search_budget=10, searches_done=3, max_steps=8)
    r = await client.get(f"/api/v1/tasks/{t.id}")
    assert r.status_code == 200
    body = r.json()
    assert body["id"] == t.id
    assert body["topic"] == "研究 Coze"
    assert body["search_budget"] == 10
    assert body["searches_done"] == 3
    assert body["searches_remaining"] == 7
    assert body["depth"] == "standard"
    assert body["knowledge_hits"] == []  # 无历史知识


async def test_get_task_knowledge_hits_reuse(app, client):
    """已有 confirmed 报告后，同主题新任务的详情应含 knowledge_hits（reuse 策略）。

    覆盖 M5 新增字段：复算 rag.search_knowledge + freshness.evaluate。
    """
    # 任务 A：跑到 REVIEW → confirm → DONE（报告切块入库，entity="mock"）
    ra = await client.post(
        "/api/v1/research", json={"topic": "研究 Coze", "depth": "standard"}
    )
    tida = ra.json()["task_id"]
    a_review = await poll_status(client, tida, {"REVIEW", "FAILED", "PARTIAL"})
    assert a_review and a_review["status"] == "REVIEW"
    await client.post(f"/api/v1/tasks/{tida}/confirm")
    await poll_status(client, tida, {"DONE", "FAILED"}, timeout=20)

    # 任务 B：同主题，跑到 REVIEW（KNOWLEDGE 阶段命中 A 的报告块）
    rb = await client.post(
        "/api/v1/research", json={"topic": "研究 Coze", "depth": "standard"}
    )
    tidb = rb.json()["task_id"]
    b_review = await poll_status(client, tidb, {"REVIEW", "FAILED", "PARTIAL"}, timeout=30)
    assert b_review and b_review["status"] == "REVIEW"

    r = await client.get(f"/api/v1/tasks/{tidb}")
    assert r.status_code == 200
    hits = r.json()["knowledge_hits"]
    assert len(hits) >= 1, "应命中任务 A 的历史报告"
    hit = hits[0]
    assert hit["task_id"] == tida
    assert hit["title"]  # entity 非空
    assert hit["version"] >= 1
    assert hit["strategy"] in {"reuse", "verify", "refresh"}
    assert hit["freshness_status"] in {"fresh", "stale", "unknown"}


# ===== GET /tasks/{id}/report =====
async def test_get_report_task_404(app, client):
    r = await client.get("/api/v1/tasks/nonexistent/report")
    assert r.status_code == 404


async def test_get_report_not_found(app, client, db):
    """任务存在但无报告 → 404。"""
    t = await db.create_task("研究 Coze", None, None)
    r = await client.get(f"/api/v1/tasks/{t.id}/report")
    assert r.status_code == 404


async def test_get_report_success(app, client):
    """研究达 REVIEW → 有报告；GET report 返回 6 节。"""
    tid = await _create_review_task(client)
    r = await client.get(f"/api/v1/tasks/{tid}/report")
    assert r.status_code == 200
    body = r.json()
    assert body["task_id"] == tid
    assert len(body["sections"]) == 6
    assert body["version"] >= 1


async def test_get_report_version_not_found(app, client):
    """指定不存在的 version → 404。"""
    tid = await _create_review_task(client)
    r = await client.get(f"/api/v1/tasks/{tid}/report?version=999")
    assert r.status_code == 404


# ===== GET /tasks/{id}/feedbacks =====
async def test_get_feedbacks_task_404(app, client):
    r = await client.get("/api/v1/tasks/nonexistent/feedbacks")
    assert r.status_code == 404


async def test_get_feedbacks_empty(app, client, db):
    t = await db.create_task("研究 Coze", None, None)
    r = await client.get(f"/api/v1/tasks/{t.id}/feedbacks")
    assert r.status_code == 200
    assert r.json() == {"feedbacks": []}


async def test_get_feedbacks_returns_history(app, client, db):
    """db 插入反馈 → GET 返回历史。"""
    t = await db.create_task("研究 Coze", None, None)
    await db.insert_feedback(t.id, "补充定价", round=1)
    await db.insert_feedback(t.id, "补充竞品", round=2)
    r = await client.get(f"/api/v1/tasks/{t.id}/feedbacks")
    assert r.status_code == 200
    fbs = r.json()["feedbacks"]
    assert len(fbs) == 2
    assert fbs[0]["message"] == "补充定价"
    assert fbs[1]["round"] == 2


# ===== 辅助 =====
async def _create_review_task(client) -> str:
    """POST /research 并 poll 到 REVIEW。"""
    r = await client.post("/api/v1/research", json={"topic": "研究 Coze", "depth": "standard"})
    tid = r.json()["task_id"]
    final = await poll_status(client, tid, {"REVIEW", "FAILED", "PARTIAL"})
    assert final is not None and final["status"] == "REVIEW", "研究未达 REVIEW"
    return tid
