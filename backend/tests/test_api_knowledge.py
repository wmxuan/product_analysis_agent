"""知识库路由测试（GET /knowledge/search, POST /knowledge/{id}/mark-stale）。

需 confirmed 块入库：跑研究到 REVIEW → confirm（index_report）→ 可检索。
"""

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


# ===== GET /knowledge/search =====
async def test_search_missing_query_422(app, client):
    """缺 q 参数 → 422（Query 必填）。"""
    r = await client.get("/api/v1/knowledge/search")
    assert r.status_code == 422


async def test_search_empty_results_when_no_knowledge(app, client):
    """无 confirmed 块 → 空结果（不报错）。"""
    r = await client.get("/api/v1/knowledge/search?q=Coze")
    assert r.status_code == 200
    assert r.json() == {"results": [], "query": "Coze"}


async def test_search_returns_confirmed_chunks(app, client):
    """confirm 后报告切块入库 → 搜索命中。"""
    report_id = await _create_done_task(client)
    assert report_id > 0
    r = await client.get("/api/v1/knowledge/search?q=Coze")
    assert r.status_code == 200
    results = r.json()["results"]
    assert results, "应有知识库命中"
    first = results[0]
    assert "type" in first
    assert "score" in first
    assert "content" in first
    assert first["score"] >= 0.0


async def test_search_top_k_param(app, client):
    """top_k 限制返回条数。"""
    await _create_done_task(client)
    r = await client.get("/api/v1/knowledge/search?q=Coze&top_k=1")
    assert r.status_code == 200
    assert len(r.json()["results"]) <= 1


# ===== POST /knowledge/{report_id}/mark-stale =====
async def test_mark_stale_404(app, client):
    """report_id 不存在 → 404。"""
    r = await client.post("/api/v1/knowledge/99999/mark-stale")
    assert r.status_code == 404


async def test_mark_stale_success(app, client):
    """存在报告 → 200 + freshness_status=stale。"""
    report_id = await _create_done_task(client)
    r = await client.post(f"/api/v1/knowledge/{report_id}/mark-stale")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["report_id"] == report_id
    assert body["freshness_status"] == "stale"


async def test_mark_stale_idempotent(app, client):
    """重复标记 stale → 200 幂等。"""
    report_id = await _create_done_task(client)
    r1 = await client.post(f"/api/v1/knowledge/{report_id}/mark-stale")
    r2 = await client.post(f"/api/v1/knowledge/{report_id}/mark-stale")
    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r2.json()["freshness_status"] == "stale"


# ===== GET /knowledge/reports（M5 新增：confirmed 报告列表）=====
async def test_reports_empty_without_confirmed(app, client):
    """无 confirmed 报告 → 空列表。"""
    r = await client.get("/api/v1/knowledge/reports")
    assert r.status_code == 200
    assert r.json()["reports"] == []


async def test_reports_lists_confirmed_only(app, client):
    """仅 confirmed 报告入列表，含 topic/version/freshness_status/coverage。"""
    report_id = await _create_done_task(client)

    # 另起一个未确认的任务（draft 不应出现）
    r2 = await client.post(
        "/api/v1/research", json={"topic": "研究 Notion", "depth": "standard"}
    )
    tid2 = r2.json()["task_id"]
    await poll_status(client, tid2, {"REVIEW", "FAILED", "PARTIAL"})

    r = await client.get("/api/v1/knowledge/reports")
    assert r.status_code == 200
    reports = r.json()["reports"]
    assert len(reports) == 1, "draft 报告不应进入列表"
    rep = reports[0]
    assert rep["report_id"] == report_id
    assert rep["topic"]  # entity 或 topic 非空
    assert rep["version"] >= 1
    assert rep["freshness_status"] in {"fresh", "stale", "unknown"}
    assert isinstance(rep["coverage"], dict)


# ===== 辅助 =====
async def _create_done_task(client) -> int:
    """POST /research → poll REVIEW → POST /confirm → DONE。返回 report.id。"""
    r = await client.post("/api/v1/research", json={"topic": "研究 Coze", "depth": "standard"})
    tid = r.json()["task_id"]
    final = await poll_status(client, tid, {"REVIEW", "FAILED", "PARTIAL"})
    assert final is not None and final["status"] == "REVIEW", "研究未达 REVIEW"

    await client.post(f"/api/v1/tasks/{tid}/confirm")
    done = await poll_status(client, tid, {"DONE", "FAILED"}, timeout=20)
    assert done is not None and done["status"] in {"DONE", "FAILED"}

    # 取 report.id
    rep = await client.get(f"/api/v1/tasks/{tid}/report")
    return rep.json()["id"]
