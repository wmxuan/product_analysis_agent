"""知识库路由（PRD §5.1 知识沉淀 + §5.2 新鲜度）。

- GET /knowledge/search?q=关键词：人可读结果（报告块/块，带 task 标题/版本/分数）
- POST /knowledge/{report_id}/mark-stale：标记报告过期（幂等）
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

from app.agent import rag
from app.infra.config import get_settings
from app.infra.db import Database
from app.infra.embedding import get_embedding

router = APIRouter(prefix="/api/v1", tags=["knowledge"])


def _get_db(request: Request) -> Database:
    return request.app.state.db


@router.get("/knowledge/reports")
async def list_reports(request: Request, limit: int = Query(50, ge=1, le=200)) -> dict:
    """confirmed 报告列表（知识库页）：按 researched_at 倒序。"""
    db = _get_db(request)
    rows = await db.list_confirmed_reports(limit=limit)
    return {
        "reports": [
            {
                "report_id": r["report_id"],
                "task_id": r["task_id"],
                "topic": r["entity"] or r["topic"],
                "researched_at": r["researched_at"],
                "version": r["version"],
                "freshness_status": r["freshness_status"],
                "coverage": r["coverage"],
            }
            for r in rows
        ]
    }


@router.get("/knowledge/search")
async def search_knowledge(
    request: Request,
    q: str = Query(..., min_length=1),
    top_k: int = Query(5, ge=1, le=20),
) -> dict:
    db = _get_db(request)
    embedding = get_embedding(get_settings())
    hits = await rag.search_knowledge(q, top_k, embedding, db)

    results = []
    for h in hits:
        task = await db.get_task(h.task_id)
        report = await db.get_report(h.task_id)
        results.append(
            {
                "type": "report" if h.is_report else "chunk",
                "task_id": h.task_id,
                "report_version": report.version if report else None,
                "title": (task.entity or task.topic) if task else None,
                "content": h.content[:300],
                "source_url": h.source_url,
                "score": round(h.score, 4),
                "researched_at": report.researched_at if report else None,
            }
        )
    return {"results": results, "query": q}


@router.post("/knowledge/{report_id}/mark-stale")
async def mark_stale(report_id: int, request: Request) -> dict:
    """标记报告 freshness_status=stale。不存在 → 404；已 stale → 200 幂等。"""
    db = _get_db(request)
    ok = await db.update_report_freshness_by_report_id(report_id, "stale")
    if not ok:
        raise HTTPException(status_code=404, detail="report not found")
    return {"ok": True, "report_id": report_id, "freshness_status": "stale"}
