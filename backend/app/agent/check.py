"""M2 积木冒烟：mock 下依次验证 意图→规划→工具→检索→记忆→状态机→质检 链路。

运行：MOCK_MODE=true python -m app.agent.check
"""

from __future__ import annotations

import asyncio
import os
import tempfile

from app.agent import intent, memory, planner, qc, rag, task, tools
from app.infra.config import get_settings, reset_settings_cache
from app.infra.db import Database
from app.infra.embedding import get_embedding
from app.infra.llm import get_llm
from app.infra.logger import log_event, setup_logger
from app.infra.search import get_search_adapter
from app.models import Report


async def main() -> None:
    # 强制 mock 全链
    os.environ["MOCK_MODE"] = "true"
    reset_settings_cache()
    s = get_settings()

    setup_logger(s.LOG_LEVEL, s.LOG_DIR)
    log_event("m2_smoke", "start")

    print("=" * 60)
    print("agent 积木冒烟（mock 模式）")
    print("=" * 60)

    llm = get_llm(s)

    # 1. 意图（MockLLM 反射构造 entity="mock"，演示链路；真实值由 LLM 解析）
    ir = await intent.parse_intent("帮我深度研究 Coze", llm)
    entity = ir.intent.entity if ir.intent else None
    print(
        f"[intent] entity={entity} depth={ir.intent.depth if ir.intent else '-'} "
        f"need_input={ir.need_input}"
    )

    # 2. 规划（MockLLM 返回空 → 兜底模板含 entity）
    plan = await planner.build_plan(entity, ir.intent.category, ir.intent.depth, llm=llm)
    print(f"[planner] {len(plan.keywords)} 关键词: {plan.keywords[:3]}")

    # 3. 状态机
    db = Database(os.path.join(tempfile.mkdtemp(prefix="agent_m2_"), "m2.db"))
    await db.init()
    tm = task.TaskManager(db)
    t = await tm.create(
        "研究 Coze", entity, ir.intent.category, ir.intent.depth, s.MAX_SEARCH_BUDGET, s.MAX_STEPS
    )
    t = await tm.transition(t.id, task.TaskStatus.INTENT)
    t = await tm.transition(t.id, task.TaskStatus.KNOWLEDGE)
    print(f"[task] {t.id[:8]} status={t.status} budget={t.search_budget}")

    # 4. 工具 + 检索（注入依赖）
    emb = get_embedding(s)
    tools.set_dependencies(db=db, embedding=emb, search=get_search_adapter(s))

    sr = await tools.web_search(plan.keywords[0])
    print(f"[web_search] ok={sr.ok} count={sr.data.get('count')}")

    fr = await tools.web_fetch("https://www.coze.cn")
    print(f"[web_fetch] ok={fr.ok} text_len={len(fr.data.get('text', ''))}")

    ur = await tools.db_upsert(t.id, fr.data["text"], "https://www.coze.cn")
    print(f"[db_upsert] chunks={ur.data.get('chunks')} total={ur.data.get('total')}")

    dsr = await tools.db_search(t.id, "Coze 定价", scope="current")
    print(f"[db_search current] hits={len(dsr.data.get('hits', []))}")

    # 5. 记忆
    mem = memory.Memory(t.id, db)
    await mem.mark_searched(plan.keywords[0])
    print(
        f"[memory] already_searched={await mem.already_searched(plan.keywords[0])} "
        f"fetched={await mem.already_fetched('https://www.coze.cn')}"
    )
    print(f"[memory summary] {(await mem.get_summary())[:50]}")

    # 6. 知识检索（confirmed + 报告入库）
    await db.mark_confirmed(t.id)
    report = Report(
        task_id=t.id,
        sections=[
            {
                "title": "定位",
                "content": "Coze 是字节跳动推出的新一代 AI 应用开发平台。",
                "citations": ["https://www.coze.cn"],
            }
        ],
        coverage={},
        status="draft",
    )
    n_report = await rag.index_report(report, emb, db)
    kh = await rag.search_knowledge("Coze", 5, emb, db, exclude_task=None)
    print(
        f"[knowledge] report_chunks={n_report} hits={len(kh)} "
        f"report_hit={any(h.is_report for h in kh)}"
    )

    # 7. 质检（llm=None：整节 1 断言，演示有/无来源区分）
    sections = [
        {
            "title": "定位",
            "content": "Coze 是字节推出的 AI 平台。",
            "citations": ["https://www.coze.cn"],
        },
        {"title": "定价", "content": "Coze 按量付费。", "citations": []},
    ]
    qr = await qc.check_citations(sections, db, llm=None, task_id=t.id)
    print(
        f"[qc] ok={qr.ok} total={qr.total_assertions} "
        f"no_source={qr.no_source_assertions} rate={qr.hallucination_rate:.2f}"
    )

    # 状态机收尾：KNOWLEDGE → PLANNED → ... → DONE
    for ns in (
        task.TaskStatus.PLANNED,
        task.TaskStatus.SEARCHING,
        task.TaskStatus.JUDGING,
        task.TaskStatus.WRITING,
        task.TaskStatus.REVIEW,
        task.TaskStatus.CONFIRMED,
        task.TaskStatus.DONE,
    ):
        t = await tm.transition(t.id, ns)
    print(f"[task] final status={t.status}")

    # round 上限
    r1, lim1 = await tm.round_increment(t.id)
    r2, lim2 = await tm.round_increment(t.id)
    r3, lim3 = await tm.round_increment(t.id)
    print(f"[round] {r1},{lim1} → {r2},{lim2} → {r3},{lim3}")

    await db.close()
    log_event("m2_smoke", "done", status="ok")
    print("=" * 60)
    print("✅ agent 积木 mock 全链冒烟通过")
    print("=" * 60)


if __name__ == "__main__":
    asyncio.run(main())
