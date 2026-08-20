"""研究主流程路由（PRD §3.2 + §4.1）。

- POST /research：创建任务，异步研究，立即返回 task_id
- POST /tasks/{id}/feedback：反馈迭代（需 REVIEW）
- POST /tasks/{id}/confirm：确认报告 → DONE
- POST /tasks/{id}/cancel：协作式取消

状态码：404 不存在 / 400 状态不允许 / 409 终态或达上限
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app.agent.task import MAX_ROUNDS, TaskStateError
from app.api.task_manager import TaskManager
from app.infra.config import get_settings
from app.infra.db import Database

router = APIRouter(prefix="/api/v1", tags=["research"])

# 终态：不可再反馈/确认/取消
_TERMINAL = {"DONE", "FAILED", "PARTIAL", "CANCELLED"}
_VALID_DEPTH = {"light", "standard", "deep"}


class ResearchRequest(BaseModel):
    topic: str
    depth: str = "standard"
    refresh_report_id: int | None = None


class FeedbackRequest(BaseModel):
    message: str


def _get_db(request: Request) -> Database:
    return request.app.state.db


def _get_tm(request: Request) -> TaskManager:
    return request.app.state.task_manager


@router.post("/research")
async def create_research(req: ResearchRequest, request: Request) -> dict:
    """创建研究任务并异步启动。立即返回 task_id。"""
    db = _get_db(request)
    tm = _get_tm(request)

    if not req.topic.strip():
        raise HTTPException(status_code=400, detail="topic 不能为空")
    if req.depth not in _VALID_DEPTH:
        raise HTTPException(status_code=400, detail=f"depth 必须为 {_VALID_DEPTH}")

    # refresh_report_id 存在性校验
    if req.refresh_report_id is not None:
        if await db.get_report_by_id(req.refresh_report_id) is None:
            raise HTTPException(status_code=404, detail="refresh_report_id 不存在")

    s = get_settings()
    task = await db.create_task(req.topic, entity=None, category=None, depth=req.depth)
    await db.update_task(
        task.id,
        search_budget=s.MAX_SEARCH_BUDGET,
        max_steps=s.MAX_STEPS,
    )
    if req.refresh_report_id is not None:
        await db.insert_note(task.id, f"以报告 {req.refresh_report_id} 为起点（refresh）")

    await tm.submit_research(task.id)
    return {"task_id": task.id}


@router.post("/tasks/{task_id}/feedback")
async def feedback_task(task_id: str, req: FeedbackRequest, request: Request) -> dict:
    """反馈迭代：需 REVIEW；round 达上限 → 409。返回投影 new_round/limit_reached。"""
    db = _get_db(request)
    tm = _get_tm(request)

    t = await db.get_task(task_id)
    if t is None:
        raise HTTPException(status_code=404, detail="task not found")
    if not req.message.strip():
        raise HTTPException(status_code=400, detail="message 不能为空")
    if t.status != "REVIEW":
        raise HTTPException(status_code=400, detail=f"当前状态 {t.status} 不支持反馈（需 REVIEW）")
    if t.current_round >= MAX_ROUNDS:
        raise HTTPException(status_code=409, detail="反馈已达上限，请新建任务重新研究")

    # 投影 new_round（apply_feedback 内部会真正 round_increment）
    new_round = min(t.current_round + 1, MAX_ROUNDS)
    limit_reached = new_round >= MAX_ROUNDS

    await tm.submit_incremental(task_id, "feedback", req.message)
    return {"ok": True, "new_round": new_round, "limit_reached": limit_reached}


@router.post("/tasks/{task_id}/confirm")
async def confirm_task_route(task_id: str, request: Request) -> dict:
    """确认报告 → DONE。需 REVIEW。"""
    db = _get_db(request)
    tm = _get_tm(request)

    t = await db.get_task(task_id)
    if t is None:
        raise HTTPException(status_code=404, detail="task not found")
    if t.status != "REVIEW":
        raise HTTPException(status_code=400, detail=f"当前状态 {t.status} 不可确认（需 REVIEW）")

    await tm.submit_incremental(task_id, "confirm")
    return {"ok": True}


@router.post("/tasks/{task_id}/cancel")
async def cancel_task(task_id: str, request: Request) -> dict:
    """协作式取消。终态 → 409。"""
    db = _get_db(request)
    tm = _get_tm(request)

    t = await db.get_task(task_id)
    if t is None:
        raise HTTPException(status_code=404, detail="task not found")
    if t.status in _TERMINAL:
        raise HTTPException(status_code=409, detail=f"任务已结束（{t.status}）")

    try:
        await tm.submit_cancel(task_id)
    except TaskStateError:
        # 竞态：校验后任务已转终态
        raise HTTPException(status_code=409, detail="任务已结束") from None
    return {"ok": True}
