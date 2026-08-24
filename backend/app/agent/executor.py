"""ReAct 主循环（PRD §4.1）：状态机驱动的研究流程闭环。

事件出口 EventSink（M3 用日志；M4 在此挂 SSE 网络层）。
- run_task(task_id, sink, db, llm, embedding, search, auto_confirm)
  驱动 PENDING → … → REVIEW（auto_confirm 时一路到 DONE + 知识入库）
- SEARCHING ⇄ JUDGING 循环受 search_budget / max_steps 双重护栏
- 异常 → tm.fail + error 事件，再上抛（caller 决定是否吞）
"""

from __future__ import annotations

from typing import Protocol

from loguru import logger
from pydantic import BaseModel

from app.agent import intent, memory, planner, rag, tools, writer
from app.agent.freshness import evaluate as evaluate_freshness
from app.agent.freshness import filter_fresh_hits
from app.agent.task import MAX_ROUNDS, TaskManager, TaskStateError, TaskStatus
from app.agent.writer import SECTION_TEMPLATE
from app.infra.config import get_settings
from app.infra.db import Database
from app.infra.embedding import EmbeddingClient, get_embedding
from app.infra.llm import LLMClient, LLMError, get_llm
from app.models import Report, now_iso


class EventSink(Protocol):
    """结构化事件出口（M4 SSE 实现同形态接口）。"""

    async def emit(self, task_id: str, event: dict) -> None: ...


class LogEventSink:
    """日志事件出口（task_id 绑定上下文）。"""

    async def emit(self, task_id: str, event: dict) -> None:
        logger.bind(task_id=task_id).info(event)


class PrintEventSink:
    """控制台事件出口（demo 用，直观可见流程）。"""

    async def emit(self, task_id: str, event: dict) -> None:
        print(f"[event] {task_id[:8]} {event}")


async def run_task(
    task_id: str,
    sink: EventSink | None = None,
    *,
    db: Database | None = None,
    llm: LLMClient | None = None,
    embedding: EmbeddingClient | None = None,
    search=None,
    auto_confirm: bool = False,
) -> None:
    """驱动完整研究流程。停在 REVIEW（auto_confirm=True 时到 DONE）。

    db/llm/embedding/search 缺省惰性解析并注入 tools（共用同一 db 连接）。
    """
    sink = sink or LogEventSink()
    s = get_settings()
    db = db or await _ensure_db()
    llm = llm or get_llm(s)
    embedding = embedding or get_embedding(s)
    # 注入 tools：web_search/web_fetch/db_upsert/db_search 共用同一 db/emb/search
    tools.set_dependencies(db=db, embedding=embedding, search=search)

    tm = TaskManager(db)
    mem = memory.Memory(task_id, db)

    try:
        t = await tm.get(task_id)
        if t is None:
            raise TaskStateError(f"task {task_id} not found")

        # ===== INTENT =====
        await tm.transition(task_id, TaskStatus.INTENT)
        await sink.emit(task_id, {"type": "status", "state": "INTENT"})
        ir = await intent.parse_intent(t.topic, llm)
        if ir.need_input or ir.intent is None:
            await tm.transition(task_id, TaskStatus.AWAITING_INPUT)
            await sink.emit(task_id, {"type": "need_input", "fields": ir.missing_fields})
            return
        entity = ir.intent.entity or t.topic
        await db.update_task(
            task_id,
            entity=entity,
            category=ir.intent.category,
            depth=ir.intent.depth,
        )

        # ===== KNOWLEDGE =====
        await tm.transition(task_id, TaskStatus.KNOWLEDGE)
        await sink.emit(task_id, {"type": "status", "state": "KNOWLEDGE"})
        khits = await rag.search_knowledge(entity, 5, embedding, db, exclude_task=task_id)

        # 是否有可用历史报告块：有才进 FRESHNESS 评估新鲜度；无则跳过，直接 PLANNED
        # （状态机 KNOWLEDGE→PLANNED 已合法；避免无召回时仍展示 FRESHNESS 状态造成 UX 矛盾）
        report_hits = [h for h in khits if h.is_report]

        if not report_hits:
            # 无可用报告块（完全无召回 / 仅命中零碎 chunk）→ 跳过 FRESHNESS
            strategy = "refresh"
            reason = (
                "无历史报告可用，全面搜索"
                if not khits
                else "仅命中片段无整体报告，全面搜索"
            )
            knowledge_hit_items = await _build_knowledge_hit_items(khits, strategy, db)
            await sink.emit(
                task_id,
                {
                    "type": "knowledge_hits",
                    "hits": knowledge_hit_items,
                    "total": len(knowledge_hit_items),
                },
            )
            await sink.emit(
                task_id, {"type": "freshness", "strategy": strategy, "reason": reason}
            )
            # KNOWLEDGE → PLANNED（绕过 FRESHNESS）
            await tm.transition(task_id, TaskStatus.PLANNED)
            gaps = None
            # 召回的零碎 chunk 作素材参考喂 writer（不跳过搜索，仅作 RAG 补充）；
            # 先过滤过时 chunk（超期或所属报告标 stale 的不喂），避免误导写作
            base_hits = await filter_fresh_hits(khits, db)
        else:
            # 有历史报告块 → KNOWLEDGE → FRESHNESS，评估 reuse/verify/refresh
            await tm.transition(task_id, TaskStatus.FRESHNESS)
            fd = await evaluate_freshness(khits, db, llm)
            knowledge_hit_items = await _build_knowledge_hit_items(
                fd.hits, fd.strategy, db
            )
            await sink.emit(
                task_id,
                {
                    "type": "knowledge_hits",
                    "hits": knowledge_hit_items,
                    "total": len(knowledge_hit_items),
                },
            )
            await sink.emit(
                task_id,
                {"type": "freshness", "strategy": fd.strategy, "reason": fd.reason},
            )
            strategy = fd.strategy

            # 三策略（reuse / verify / refresh）统一 FRESHNESS → PLANNED → SEARCHING
            # （按业务原则：新研究永远产出新报告，知识库只影响搜索预算与方向，绝不跳过搜索）
            await tm.transition(task_id, TaskStatus.PLANNED)
            # gaps：REUSE 走 reuse_keywords（旧报告逐段验证清单）；VERIFY 走 verify_keywords（易变维度核查）
            gaps: list[str] | None = None
            if strategy == "reuse":
                gaps = fd.reuse_keywords
            elif strategy == "verify":
                gaps = fd.verify_keywords
            # 历史命中（报告块 + chunk）作素材参考喂 writer：
            # 先过滤过时非报告 chunk，再 writer 内 _hit_relevant 按节相关性过滤，双层防污染
            base_hits = await filter_fresh_hits(fd.hits, db)

        # ===== PLANNED → SEARCHING ⇄ JUDGING → WRITING =====
        # 无召回 / 仅片段 / verify / refresh 在此汇合（均处于 PLANNED 状态）
        plan = await planner.build_plan(
            entity, ir.intent.category, ir.intent.depth, gaps=gaps, llm=llm
        )
        await sink.emit(
            task_id, {"type": "plan", "keywords": plan.keywords, "strategy": strategy}
        )

        coverage: dict = {}
        base_budget = t.search_budget or s.MAX_SEARCH_BUDGET
        # 策略预算系数：REUSE 减半（验证清单，少搜） / VERIFY 中量 / REFRESH 全量
        # 三策略都走搜索；预算区别是知识库"省多少/准多少"的核心
        _budget_coef = {"reuse": 0.5, "verify": 0.75, "refresh": 1.0}
        coef = _budget_coef.get(strategy, 1.0)
        budget: int = max(2, int(base_budget * coef))
        max_steps = t.max_steps or s.MAX_STEPS
        searches_done = 0
        steps = 0
        keywords = list(plan.keywords)
        ki = 0  # 关键词队列游标（避免重复取队首）

        # 至少一轮 SEARCHING→JUDGING（即使 budget=0 也走一次以合法转入 WRITING）
        while True:
            # 协作式取消：每轮检查任务是否被 CANCELLED
            if await _is_cancelled(task_id, tm, sink):
                return
            await tm.transition(task_id, TaskStatus.SEARCHING)
            if ki < len(keywords) and searches_done < budget:
                kw = keywords[ki]
                ki += 1
                if not await mem.already_searched(kw):
                    await _search_fetch_upsert(task_id, kw, mem, sink)
                    await mem.mark_searched(kw)
                searches_done += 1
                await db.update_task(task_id, searches_done=searches_done)
            steps += 1

            await tm.transition(task_id, TaskStatus.JUDGING)
            coverage, gaps_eval, sufficient = await _judge(task_id, entity, embedding, db)
            await sink.emit(
                task_id,
                {
                    "type": "judge",
                    "coverage": coverage,
                    "sufficient": sufficient,
                    "steps": steps,
                    "searches": searches_done,
                },
            )
            if sufficient or searches_done >= budget or steps >= max_steps:
                break
            # 关键词队列耗尽 → 用缺口重新规划补搜
            if ki >= len(keywords):
                plan = await planner.build_plan(
                    entity, ir.intent.category, ir.intent.depth, gaps=gaps_eval, llm=llm
                )
                keywords = list(plan.keywords)
                ki = 0
                await sink.emit(
                    task_id,
                    {"type": "replan", "gaps": gaps_eval, "keywords": keywords},
                )

        # ===== WRITING =====
        if await _is_cancelled(task_id, tm, sink):
            return
        await tm.transition(task_id, TaskStatus.WRITING)
        await sink.emit(task_id, {"type": "status", "state": "WRITING"})
        base = base_hits
        report = await writer.write_report(
            task_id,
            coverage,
            base_hits=base,
            db=db,
            llm=llm,
            embedding=embedding,
            sink=sink,
        )
        await tm.transition(task_id, TaskStatus.REVIEW)
        await sink.emit(task_id, {"type": "status", "state": "REVIEW"})
        await sink.emit(
            task_id,
            {
                "type": "report_ready",
                "strategy": strategy,
                "version": report.version,
                "coverage": report.coverage,
            },
        )
        if auto_confirm:
            await confirm_task(task_id, sink, db=db, embedding=embedding)

    except TaskStateError:
        # 协作式取消竞态安全网：转换失败因任务已被 CANCELLED → 优雅退出不 fail
        cur = await tm.get(task_id)
        if cur is not None and cur.status == TaskStatus.CANCELLED.value:
            await sink.emit(task_id, {"type": "status", "state": "CANCELLED"})
            return
        raise
    except Exception as e:  # noqa: BLE001 - 顶层兜底，记失败码
        await tm.fail(task_id, "EXECUTOR_ERROR", str(e))
        await sink.emit(task_id, {"type": "error", "code": "EXECUTOR_ERROR", "message": str(e)})
        raise


async def _search_fetch_upsert(
    task_id: str, keyword: str, mem: memory.Memory, sink: EventSink, max_fetch: int | None = None
) -> None:
    """单个关键词：搜索 → 抓取（去重）→ 入库。单条失败不影响其他。

    max_fetch 默认从 config.SEARCH_MAX_FETCH 读（v1=5）。
    web_fetch 失败时 emit fetch_fail 事件（用户可见，便于排障）。

    新增细粒度事件（UI 可展开查看具体内容/标题/切块数）：
      * search_hit：搜索返回的命中列表（每条 title/url/snippet）
      * fetch：抓取成功（title + text_len + url + keyword）
      * index：切块入库（chunks / total_sources / total_chunks）
    search_round（末尾汇总）：保留，同时带上 hits/fetches 数量。
    """
    if max_fetch is None:
        max_fetch = get_settings().SEARCH_MAX_FETCH
    sr = await tools.web_search(keyword, max_results=5)
    if not sr.ok:
        await sink.emit(task_id, {"type": "search_fail", "keyword": keyword, "error": sr.error})
        return

    hits_all = sr.data.get("results", []) or []
    hits_trim = [
        {
            "title": r.get("title", "")[:180],
            "url": r.get("url", "")[:500],
            "snippet": (r.get("snippet") or "")[:300],
        }
        for r in hits_all
        if r.get("url")
    ]
    await sink.emit(
        task_id,
        {"type": "search_hit", "keyword": keyword, "hits": hits_trim, "total": len(hits_trim)},
    )

    fetched = 0
    new_urls = 0
    fetch_ok_count = 0
    for r in hits_all:
        url = r.get("url", "")
        if not url or await mem.already_fetched(url):
            continue
        new_urls += 1
        fr = await tools.web_fetch(url)
        if not fr.ok or not fr.data.get("text"):
            # 可见性：抓取失败发事件（用户能看到哪些 URL 失败 + 原因）
            await sink.emit(
                task_id,
                {
                    "type": "fetch_fail",
                    "keyword": keyword,
                    "url": url,
                    "error": fr.error if not fr.ok else "empty content",
                },
            )
            continue
        res = await tools.db_upsert(task_id, fr.data["text"], url)
        fetched += 1
        fetch_ok_count += 1
        data = res.data if res.ok else {}
        await sink.emit(
            task_id,
            {
                "type": "fetch",
                "keyword": keyword,
                "url": url,
                "title": (fr.data.get("title") or "")[:200],
                "text_len": len(fr.data["text"]) if fr.data.get("text") else 0,
                "chunks": int(data.get("chunks", 0) or 0),
                "total_chunks": int(data.get("total", 0) or 0),
            },
        )
        await sink.emit(
            task_id,
            {
                "type": "index",
                "url": url,
                "total_sources": new_urls,
                "chunks": int(data.get("chunks", 0) or 0),
                "total_chunks": int(data.get("total", 0) or 0),
            },
        )
        if fetched >= max_fetch:
            break
    await sink.emit(
        task_id,
        {
            "type": "search_round",
            "keyword": keyword,
            "fetched": fetched,
            "new_urls": new_urls,
            "hits_count": len(hits_trim),
            "fetch_ok": fetch_ok_count,
        },
    )


async def _is_cancelled(task_id: str, tm: TaskManager, sink: EventSink) -> bool:
    """协作式取消检查：任务被置 CANCELLED 则 emit 并返回 True（优雅退出）。"""
    t = await tm.get(task_id)
    if t is not None and t.status == TaskStatus.CANCELLED.value:
        await sink.emit(task_id, {"type": "status", "state": "CANCELLED"})
        return True
    return False


async def _judge(
    task_id: str, entity: str, embedding: EmbeddingClient, db: Database
) -> tuple[dict, list[str], bool]:
    """信息充分性判断（v1 启发式）：逐节检索 → 覆盖度 + 缺口 + 是否达标。

    覆盖度 = min(100, 命中块数*40)（top_k=3）；达标 = 总块数 ≥4 且缺口 ≤2。

    技术债（harness 确认，2026-08-20）：v1 用计数启发式而非 LLM 评估覆盖度。
    - M4+：接入 LLM 判断各节覆盖度（替代 len(hits)*40）。
    - M6：用评测集校准达标阈值（总块数/缺口数/相似度门槛）。
    """
    coverage: dict = {}
    gaps: list[str] = []
    for idx, tmpl in SECTION_TEMPLATE.items():
        q = f"{entity} {tmpl['query_hint']}"
        hits = await rag.search_current(task_id, q, top_k=3, embedding=embedding, db=db)
        sc = min(100, len(hits) * 40)
        coverage[str(idx)] = sc
        if sc < 50:
            gaps.append(tmpl["title"])
    total = await db.count_chunks(task_id)
    sufficient = total >= 4 and len(gaps) <= 2
    return coverage, gaps, sufficient


async def _build_knowledge_hit_items(
    hits: list, strategy: str, db: Database
) -> list[dict]:
    """组装 knowledge_hits 事件条目（与 GET /tasks/{id}.knowledge_hits 响应结构一致）。

    每条 hit 回查所属 task/report，取 title/version/freshness_status；
    strategy 是全局新鲜度决策（reuse/verify/refresh），所有条目共享。
    """
    items: list[dict] = []
    for h in hits:
        src_task = await db.get_task(h.task_id)
        src_report = await db.get_report(h.task_id)
        items.append(
            {
                "task_id": h.task_id,
                "title": (src_task.entity or src_task.topic) if src_task else None,
                "version": src_report.version if src_report else None,
                "strategy": strategy,
                "freshness_status": (
                    src_report.freshness_status if src_report else "unknown"
                ),
            }
        )
    return items


async def _reuse_report(task_id: str, hits: list, db: Database) -> None:
    """复用策略：把相似度最高的历史报告拷贝为本任务草稿，并补记来源 task_id。"""
    report_hits = [h for h in hits if h.is_report]
    if not report_hits:
        return
    top = max(report_hits, key=lambda h: h.score)
    src = await db.get_report(top.task_id)
    if src is None:
        return
    new = Report(
        task_id=task_id,
        sections=src.sections,
        coverage=src.coverage,
        status="draft",
        freshness_status="reuse",
    )
    await db.upsert_report(new)
    # 补记 reuse 来源（一行 notes，便于追溯）
    await db.insert_note(task_id, f"reuse_source: report://{top.task_id} score={top.score:.3f}")


async def confirm_task(
    task_id: str,
    sink: EventSink | None = None,
    *,
    db: Database | None = None,
    embedding: EmbeddingClient | None = None,
    version: int | None = None,
) -> int:
    """REVIEW → CONFIRMED → DONE：标记确认 → 报告切块入库 → 状态推进。

    M4 API confirm 与 demo auto_confirm 共用此入口（DRY）。
    version：用户指定要定稿入库的版本号；None 则取最新版本（向后兼容）。
      指定版本时从 report_versions 读该版本快照内容，写回 reports 主表（知识库只读主表），
      使知识库只展示该版本；其余版本仅留历史快照，不进知识库。
    完成 emit {"type":"status","state":"DONE","indexed_chunks":n,"confirmed_version":v}
    （"status" 类型，与报告生成完成的 report_ready 区分语义）。返回入库块数。
    """
    sink = sink or LogEventSink()
    db = db or await _ensure_db()
    embedding = embedding or get_embedding(get_settings())
    tm = TaskManager(db)
    latest = await db.get_report(task_id)  # reports 主表最新行
    if latest is None:
        await sink.emit(task_id, {"type": "error", "code": "NO_REPORT", "message": "无报告可确认"})
        return 0
    # 确定要定稿的版本：未指定取最新；指定则读该版本快照（report_versions）
    if version is not None:
        report = await db.get_report(task_id, version)
        if report is None:
            await sink.emit(
                task_id,
                {"type": "error", "code": "VERSION_NOT_FOUND",
                 "message": f"版本 {version} 不存在"},
            )
            return 0
    else:
        report = latest
        version = latest.version
    # 把选定版本内容写回 reports 主表（知识库只读主表）并标 confirmed
    await db.publish_report_version(task_id, version, report)
    await db.mark_confirmed(task_id)
    n = await rag.index_report(report, embedding, db)
    # researched_at 兜底：publish 已优先取版本快照时间，仍为空则以确认时刻补
    await db.ensure_researched_at(task_id, fallback=now_iso())
    await tm.transition(task_id, TaskStatus.CONFIRMED)
    await tm.transition(task_id, TaskStatus.DONE)
    await sink.emit(
        task_id,
        {"type": "status", "state": "DONE",
         "indexed_chunks": n, "confirmed_version": version},
    )
    return n


# ===== 反馈迭代（REVIEW → 增量重写）=====
class _FeedbackPlan(BaseModel):
    """LLM 解析反馈：重写哪些节 + 补搜关键词。"""

    sections: list[int] = []
    keywords: list[str] = []


async def apply_feedback(
    task_id: str,
    message: str,
    sink: EventSink | None = None,
    *,
    db: Database | None = None,
    llm: LLMClient | None = None,
    embedding: EmbeddingClient | None = None,
    search=None,
) -> Report | None:
    """用户反馈 → 增量重写（PRD 人在环上「反馈」入口）。

    REVIEW → SEARCHING（针对性补搜）→ JUDGING → WRITING（incremental）→ REVIEW。
    - 记录 feedback、round +1（≤ MAX_ROUNDS=3）
    - 达上限：不迭代，返回当前报告（feedback_blocked 事件）
    - 增量重写 → upsert_report version+1
    """
    sink = sink or LogEventSink()
    s = get_settings()
    db = db or await _ensure_db()
    llm = llm or get_llm(s)
    embedding = embedding or get_embedding(s)
    tools.set_dependencies(db=db, embedding=embedding, search=search)

    tm = TaskManager(db)
    mem = memory.Memory(task_id, db)

    try:
        t = await tm.get(task_id)
        if t is None:
            raise TaskStateError(f"task {task_id} not found")

        # round 上限护栏（US-13：≤3 轮）
        if t.current_round >= MAX_ROUNDS:
            await sink.emit(
                task_id,
                {
                    "type": "feedback_blocked",
                    "round": t.current_round,
                    "reason": f"已达迭代上限 {MAX_ROUNDS}",
                },
            )
            return await db.get_report(task_id)

        await db.insert_feedback(task_id, message, round=t.current_round)
        new_round, limit_reached = await tm.round_increment(task_id)

        # LLM 解析反馈 → 重写节 + 补搜关键词
        fplan = await _parse_feedback(message, llm)
        entity = t.entity or t.topic
        # 关键词强制 entity 前缀：避免"市占率"变成搜空调/家电 TOP10 市占（护栏 r1）
        prefixed_kws: list[str] = []
        for kw in fplan.keywords:
            if not kw:
                continue
            if entity.lower() in kw.lower():
                prefixed_kws.append(kw)
            else:
                prefixed_kws.append(f"{entity} {kw}")
        fplan.keywords = prefixed_kws
        # sections 为空：按「关键词/反馈文本→节号」规则映射，还空就放弃改写（r2：再默认全节=写坏其他节）
        if not fplan.sections:
            fplan.sections = _sections_from_hint(entity, message, fplan.keywords)
        sections = fplan.sections or []
        await sink.emit(
            task_id,
            {
                "type": "feedback",
                "round": new_round,
                "limit_reached": limit_reached,
                "rewrite_sections": sections,
                "keywords": fplan.keywords,
            },
        )
        if not sections and not fplan.keywords:
            await sink.emit(
                task_id,
                {
                    "type": "feedback_fail",
                    "round": new_round,
                    "reason": "未能识别要改写的节或补搜关键词，请在反馈中明确要修改的节（如「商业影响」「节5」）或需要补搜的主题。",
                },
            )
            # 仍落盘 feedback，但报告 version 不变，退回 REVIEW
            return await db.get_report(task_id)

        # REVIEW → SEARCHING：针对性补搜
        await tm.transition(task_id, TaskStatus.SEARCHING)
        for kw in fplan.keywords:
            if not await mem.already_searched(kw):
                await _search_fetch_upsert(task_id, kw, mem, sink)
                await mem.mark_searched(kw)

        await tm.transition(task_id, TaskStatus.JUDGING)
        coverage, gaps, _ = await _judge(task_id, entity, embedding, db)
        await sink.emit(
            task_id, {"type": "judge", "coverage": coverage, "gaps": gaps, "round": new_round}
        )

        # WRITING：增量重写指定节
        await tm.transition(task_id, TaskStatus.WRITING)
        await sink.emit(task_id, {"type": "status", "state": "WRITING"})
        report = await writer.write_report(
            task_id,
            coverage,
            db=db,
            llm=llm,
            embedding=embedding,
            incremental_sections=sections,
            sink=sink,
        )
        await tm.transition(task_id, TaskStatus.REVIEW)
        await sink.emit(task_id, {"type": "status", "state": "REVIEW"})
        await sink.emit(
            task_id,
            {
                "type": "report_ready",
                "version": report.version,
                "round": new_round,
                "rewritten": sections,
            },
        )
        return report

    except Exception as e:  # noqa: BLE001
        await tm.fail(task_id, "FEEDBACK_ERROR", str(e))
        await sink.emit(task_id, {"type": "error", "code": "FEEDBACK_ERROR", "message": str(e)})
        raise


async def _parse_feedback(message: str, llm: LLMClient) -> _FeedbackPlan:
    """LLM 解析反馈为 {重写节, 补搜关键词}。失败兜底空（交由规则映射/拒绝，不再全节重写）。"""
    system = (
        "你是竞品研究反馈解析器。根据用户反馈决定：\n"
        "- sections：需重写的报告节号（1-6 的子集，1=背景与问题,2=解决方案,3=技术选型,4=产品决策,5=商业影响,6=可借鉴与风险）\n"
        "- keywords：需补搜的关键词（不要含研究对象名称，后续会自动拼接）\n"
        "只输出 JSON。"
    )
    try:
        return await llm.complete_json(
            f"用户反馈：{message}", _FeedbackPlan, system=system, temperature=0.0
        )
    except LLMError as e:
        logger.warning(f"反馈解析失败，交由规则层兜底: {e.error_code}")
        return _FeedbackPlan()


# 关键词/反馈文本 → 节号映射（LLM 返回空 sections 时兜底，避免默认全节重写写错节）
_SECTION_HINT_MAP: dict[int, list[str]] = {
    1: ["背景", "问题", "定位", "痛点", "机会", "推出时间", "历程"],
    2: ["解决", "方案", "功能", "产品形态", "目标用户", "核心能力", "用法"],
    3: ["技术", "选型", "架构", "模型", "算法", "框架", "实现", "底层"],
    4: ["产品决策", "决策", "取舍", "选择", "tradeoff", "权衡", "定价模式", "版本策略", "路线"],
    5: [
        "商业影响",
        "商业",
        "市占率",
        "市场份额",
        "份额",
        "营收",
        "收入",
        "估值",
        "融资",
        "付费",
        "用户规模",
        "GMV",
        "市场",
        "竞品对比",
        "竞争",
        "格局",
        "行业地位",
        "增长率",
    ],
    6: ["借鉴", "风险", "挑战", "建议", "教训", "启示", "威胁", "机会成本"],
}


def _sections_from_hint(entity: str, message: str, keywords: list[str]) -> list[int]:
    """基于反馈文本+关键词做规则匹配，返回候选节号（可能空）。

    匹配策略：message / keywords 任一包含节关键词 → 命中。
    节号（"节5"/"第5节"）写法直接匹配。
    """
    haystack = (entity + " " + message + " " + " ".join(keywords)).lower()
    found: set[int] = set()
    # 先匹配「节N / 第N节」
    for n in range(1, 7):
        if f"节{n}" in haystack or f"第{n}节" in haystack or f"[{n}]" in haystack:
            found.add(n)
    # 再匹配关键词
    for sid, words in _SECTION_HINT_MAP.items():
        for w in words:
            if w.lower() in haystack:
                found.add(sid)
                break
    return sorted(found)


# ===== 惰性 db（run_task 运行时用；测试注入 db 不走此路径）=====
_db: Database | None = None


async def _ensure_db() -> Database:
    global _db
    if _db is None:
        _db = Database(get_settings().DB_PATH)
        await _db.init()
    return _db
