"""任务查询路由（PRD §3.2 任务详情控制台数据）。

- GET /tasks：列表（倒序，limit=50）
- GET /tasks/{id}：详情（含 search_budget 已用/剩余、current_round）
- GET /tasks/{id}/report?version=n：报告（版本参数；不存在 → 404）
- GET /tasks/{id}/feedbacks：反馈历史
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

from app.infra.db import Database

router = APIRouter(prefix="/api/v1", tags=["tasks"])


def _get_db(request: Request) -> Database:
    return request.app.state.db


@router.get("/tasks")
async def list_tasks(request: Request, limit: int = Query(50, ge=1, le=200)) -> dict:
    db = _get_db(request)
    tasks = await db.list_tasks(limit=limit)
    return {
        "tasks": [
            {
                "id": t.id,
                "topic": t.topic,
                "entity": t.entity,
                "status": t.status,
                "depth": t.depth,
                "round": t.current_round,
                "created_at": t.created_at,
                "updated_at": t.updated_at,
            }
            for t in tasks
        ]
    }


@router.get("/tasks/{task_id}")
async def get_task(task_id: str, request: Request) -> dict:
    db = _get_db(request)
    t = await db.get_task(task_id)
    if t is None:
        raise HTTPException(status_code=404, detail="task not found")
    budget = t.search_budget or 0
    return {
        "id": t.id,
        "topic": t.topic,
        "entity": t.entity,
        "category": t.category,
        "status": t.status,
        "depth": t.depth,
        "round": t.current_round,
        "search_budget": budget,
        "searches_done": t.searches_done,
        "searches_remaining": max(0, budget - t.searches_done),
        "max_steps": t.max_steps,
        "created_at": t.created_at,
        "updated_at": t.updated_at,
    }


@router.get("/tasks/{task_id}/report")
async def get_report(
    task_id: str,
    request: Request,
    version: int | None = Query(None, ge=1),
) -> dict:
    db = _get_db(request)
    if await db.get_task(task_id) is None:
        raise HTTPException(status_code=404, detail="task not found")
    report = await db.get_report(task_id, version=version)
    if report is None:
        raise HTTPException(status_code=404, detail="report not found")
    return {
        "id": report.id,
        "task_id": report.task_id,
        "sections": report.sections,
        "coverage": report.coverage,
        "status": report.status,
        "version": report.version,
        "researched_at": report.researched_at,
        "freshness_status": report.freshness_status,
    }


@router.get("/tasks/{task_id}/feedbacks")
async def get_feedbacks(task_id: str, request: Request) -> dict:
    db = _get_db(request)
    if await db.get_task(task_id) is None:
        raise HTTPException(status_code=404, detail="task not found")
    fbs = await db.get_feedbacks(task_id)
    return {
        "feedbacks": [
            {"id": f.id, "message": f.message, "round": f.round, "created_at": f.created_at}
            for f in fbs
        ]
    }
