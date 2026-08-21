"""任务查询路由（PRD §3.2 任务详情控制台数据）。

- GET /tasks：列表（倒序，limit=50）
- GET /tasks/{id}：详情（含 search_budget 已用/剩余、current_round）
- GET /tasks/{id}/report?version=n：报告（版本参数；不存在 → 404）
- GET /tasks/{id}/feedbacks：反馈历史
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

from app.agent import rag
from app.agent.freshness import evaluate as evaluate_freshness
from app.infra.config import get_settings
from app.infra.db import Database
from app.infra.embedding import get_embedding

router = APIRouter(prefix="/api/v1", tags=["tasks"])


def _get_db(request: Request) -> Database:
    return request.app.state.db


async def _assemble_knowledge_hits(task, db: Database) -> list[dict]:
    """组装历史知识命中（KnowledgePanel 数据源）。

    复算 rag.search_knowledge + freshness.evaluate（llm=None，策略为纯启发式，
    与执行期一致——LLM 仅细化 verify_keywords 不影响策略选择）。不动 executor 逻辑。
    """
    entity = task.entity or task.topic
    if not entity:
        return []
    embedding = get_embedding(get_settings())
    hits = await rag.search_knowledge(entity, 5, embedding, db, exclude_task=task.id)
    if not hits:
        return []
    fd = await evaluate_freshness(hits, db, None)
    out: list[dict] = []
    for h in fd.hits:
        src_task = await db.get_task(h.task_id)
        src_report = await db.get_report(h.task_id)
        out.append(
            {
                "task_id": h.task_id,
                "title": (src_task.entity or src_task.topic) if src_task else None,
                "version": src_report.version if src_report else None,
                "strategy": fd.strategy,
                "freshness_status": src_report.freshness_status if src_report else "unknown",
            }
        )
    return out


@router.get("/tasks")
async def list_tasks(
    request: Request,
    limit: int = Query(50, ge=1, le=200),
    exclude_done: bool = Query(False),
) -> dict:
    """任务列表。

    Query:
      exclude_done: True → 不返回 DONE（已确认定稿、已落知识库）的任务，
        用于任务列表页只显示"未落库"任务；DONE 任务通过 /knowledge/reports 看。
    """
    db = _get_db(request)
    tasks = await db.list_tasks(limit=limit, exclude_done=exclude_done)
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
    knowledge_hits = await _assemble_knowledge_hits(t, db)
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
        "knowledge_hits": knowledge_hits,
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


@router.get("/tasks/{task_id}/report_versions")
async def list_report_versions(task_id: str, request: Request) -> dict:
    """返回任务的报告版本列表（用于 UI 版本切换下拉）。"""
    db = _get_db(request)
    if await db.get_task(task_id) is None:
        raise HTTPException(status_code=404, detail="task not found")
    versions = await db.list_report_versions(task_id)
    return {"task_id": task_id, "versions": versions}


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


@router.get("/tasks/{task_id}/library")
async def get_task_library(task_id: str, request: Request) -> dict:
    """动态素材接口（解决旧设计 DynamicLibrary 只依赖 fetch/index SSE、刷新后全空问题）。

    返回三部分：
      * notes：调研过程笔记（"已查关键词 xxx"等 executor.insert_note 写入）
      * sources：抓取来源列表（URL/标题/切块数/抓取时间）
      * summary：总来源数、总切块数、已确认切块数（知识库入库进度）

    数据直接来自 DB，稳定不丢失；实时 SSE 事件仅作增量动效叠加用。
    """
    db = _get_db(request)

    # 1) 任务存在性：先查 tasks 主表；主表缺失但 report_versions 有快照（历史迁移/孤儿报告）
    #    也认为有效，返回空素材结构而非 404，避免前端 DynamicLibrary 显示红色"404"。
    async with db._lock:
        cur = await db._conn.execute("SELECT 1 FROM tasks WHERE id=? LIMIT 1", (task_id,))
        t_exists = await cur.fetchone() is not None
        if not t_exists:
            cur2 = await db._conn.execute(
                "SELECT 1 FROM report_versions WHERE task_id=? LIMIT 1", (task_id,)
            )
            v_exists = await cur2.fetchone() is not None
            if not v_exists:
                raise HTTPException(status_code=404, detail="task not found")

    notes = await db.get_notes(task_id)
    sources = await db.list_sources(task_id, limit=100)
    total_sources = len(sources)
    total_chunks = sum(int(s.get("chunk_count") or 0) for s in sources)
    confirmed_chunks = 0
    try:
        async with db._lock:
            row = await db._conn.execute(
                "SELECT COUNT(*) FROM chunks WHERE task_id=? AND is_confirmed=1", (task_id,)
            )
            rr = await row.fetchone()
            confirmed_chunks = int(rr[0]) if rr else 0
    except Exception:
        confirmed_chunks = 0
    return {
        "task_id": task_id,
        "summary": {
            "total_sources": total_sources,
            "total_chunks": total_chunks,
            "confirmed_chunks": confirmed_chunks,
        },
        "notes": [
            {
                "id": n.id,
                "content": n.content,
                "created_at": n.created_at,
            }
            for n in notes
        ],
        "sources": [
            {
                "id": s.get("id"),
                "url": s.get("url"),
                "title": s.get("title"),
                "status": s.get("status"),
                "chunk_count": int(s.get("chunk_count") or 0),
                "fetched_at": s.get("fetched_at"),
            }
            for s in sources
        ],
    }


@router.get("/tasks/{task_id}/event_history")
async def get_task_event_history(
    task_id: str,
    request: Request,
    limit: int = Query(500, ge=1, le=5000),
) -> dict:
    """历史事件流回放接口（P3 修复：详情页不显示研究进度流）。

    设计背景：
      - 任务进入终态（REVIEW/DONE/FAILED/CANCELLED）后，前端不会开启 SSE 订阅，
        仅靠 SSE.subscribe 的 DB 回放无法得到事件 → UI 进度流永远空。
      - 此接口直接从 task_events 表按 created_at 升序返回历史事件，
        loadTask 时无论是否终态都主动拉一次填充 ProgressStream。
      - 上限 5000（默认 500，与前端 MAX_EVENTS 对齐）。

    ⚠️ 本接口是 JSON 接口，**不要** 和 SSE 实时推送接口 `GET /tasks/{task_id}/events`
       重路径（StreamingResponse 长连接）。二者用途不同：
       - `/tasks/{task_id}/events` → SSE（EventSource）：持续推送后续新事件
       - `/tasks/{task_id}/event_history` → JSON：一次性拉取过去已经发生的事件

    返回：{ events: SSEEvent[] }，每个 event 都带 ts。
    """
    db = _get_db(request)
    t = await db.get_task(task_id)
    if t is None:
        raise HTTPException(status_code=404, detail="task not found")
    # list_events 已把 event_json 解析成 dict，并回填 created_at（若事件自身没有）
    raw_events = await db.list_events(task_id, limit=limit)
    events: list[dict] = []
    for ev in raw_events:
        if not isinstance(ev, dict):
            continue
        # ts 优先用事件自带；否则用 DB created_at（list_events 已填到 ev["created_at"]）
        if not ev.get("ts"):
            ev["ts"] = ev.get("created_at")
        # created_at 是 DB 入库时间，不是事件协议字段，避免与前端语义混淆
        ev.pop("created_at", None)
        events.append(ev)
    return {"events": events}
