"""6 节报告写作（PRD §3.4 报告结构 / §4.3 防幻觉）。

逐节：检索当前动态库 → LLM 生成内容 + 引用 → 引用校验（仅取已抓来源 URL）
→ 组装报告 upsert（version 递增）。支持增量重写（incremental_sections）。
"""

from __future__ import annotations

from loguru import logger
from pydantic import BaseModel

from app.agent import rag
from app.agent.qc import validate_source_urls
from app.infra.config import get_settings
from app.infra.db import Database
from app.infra.embedding import EmbeddingClient, get_embedding
from app.infra.llm import LLMClient, LLMError
from app.models import KnowledgeHit, Report

# ===== 6 节模板（PRD §3.4：必须包含 + 最少引用数）=====
SECTION_TEMPLATE: dict[int, dict] = {
    1: {
        "title": "背景与问题",
        "query_hint": "产品定位 推出时间 市场机会 用户痛点",
        "min_citations": 1,
    },
    2: {
        "title": "解决方案",
        "query_hint": "核心功能 产品形态 目标用户",
        "min_citations": 1,
    },
    3: {
        "title": "技术选型",
        "query_hint": "模型 Agent 程度 RAG 工具使用",
        "min_citations": 1,
    },
    4: {
        "title": "产品决策",
        "query_hint": "定价 入口 成本策略 分发渠道",
        "min_citations": 1,
    },
    5: {
        "title": "商业影响",
        "query_hint": "用户规模 营收 市场地位",
        "min_citations": 1,
    },
    6: {
        "title": "可借鉴与风险",
        "query_hint": "可借鉴点 风险 竞争",
        "min_citations": 1,
    },
}

_SYSTEM = (
    "你是竞品研究分析师。基于给定检索素材撰写报告某一节。\n"
    "规则：\n"
    "- 只基于素材内容作答，无依据不写（不得编造）\n"
    "- citations 必须是素材中出现过的 URL\n"
    "- 2-4 段，结论带引用\n"
    "- 数据不足时 content 简短说明并留空 citations\n"
    "只输出 JSON。"
)


class SectionOutput(BaseModel):
    """LLM 单节输出。citations 须为素材中 URL 子集。"""

    content: str
    citations: list[str] = []


def _format_context(hits: list, base_hits: list[KnowledgeHit] | None) -> str:
    """拼装检索素材文本（当前库 chunk + 可选历史命中）。"""
    lines: list[str] = []
    for h in hits:
        url = getattr(h, "source_url", "") or ""
        content = getattr(h, "content", "") or ""
        lines.append(f"[{url}] {content[:500]}")
    if base_hits:
        lines.append("\n# 历史报告基线（可参考）")
        for h in base_hits:
            lines.append(f"[{h.source_url}] {h.content[:500]}")
    return "\n".join(lines)


async def write_report(
    task_id: str,
    coverage: dict,
    base_hits: list[KnowledgeHit] | None = None,
    db: Database | None = None,
    llm: LLMClient | None = None,
    embedding: EmbeddingClient | None = None,
    incremental_sections: list[int] | None = None,
) -> Report:
    """生成 6 节报告。incremental_sections 指定重写节（默认全 6 节）。

    - db/llm/embedding 缺省惰性解析（运行时；测试/check 注入）
    - 逐节检索当前动态库 → LLM 生成 → 引用校验 → 组装
    - 无素材节标注「数据不足」
    """
    db = db or await _db_dep()
    llm = llm or _llm_dep()
    embedding = embedding or get_embedding(get_settings())

    task = await db.get_task(task_id)
    entity = (task.entity or task.topic) if task else task_id

    # 已有报告：增量重写保留未重写节
    existing = await db.get_report(task_id)
    sections: list = list(existing.sections) if existing else []
    # 补齐 6 节占位
    while len(sections) < len(SECTION_TEMPLATE):
        sections.append({})

    target = incremental_sections or list(SECTION_TEMPLATE.keys())

    # 已抓来源 URL 集合（引用校验用）
    srcs = await db.get_sources(task_id)
    source_urls = {s.url for s in srcs}

    new_coverage = dict(coverage)

    for idx in target:
        template = SECTION_TEMPLATE[idx]
        query = f"{entity} {template['query_hint']}"
        hits = await rag.search_current(task_id, query, top_k=5, embedding=embedding, db=db)
        context = _format_context(hits, base_hits)

        if not hits and not base_hits:
            sections[idx - 1] = {
                "title": template["title"],
                "content": "数据不足：未检索到相关素材。",
                "citations": [],
            }
            new_coverage[str(idx)] = max(new_coverage.get(str(idx), 0), 0)
            continue

        section = await _gen_section(llm, template["title"], context, entity)
        # 引用校验：丢弃不在已抓来源集合中的 URL
        invalid = validate_source_urls(section.citations, list(source_urls))
        if invalid:
            logger.warning(f"节{idx} 丢弃无效引用: {invalid}")
            section = section.model_copy(
                update={"citations": [u for u in section.citations if u not in set(invalid)]}
            )
        sections[idx - 1] = {
            "title": template["title"],
            "content": section.content,
            "citations": section.citations,
        }
        # 覆盖度：有有效引用即记满分（v1 启发式）
        new_coverage[str(idx)] = 100 if section.citations else max(new_coverage.get(str(idx), 0), 0)

    report = Report(
        task_id=task_id,
        sections=sections,
        coverage=new_coverage,
        status="draft",
    )
    await db.upsert_report(report)
    return await db.get_report(task_id)  # 取回含 version/id


async def _gen_section(llm: LLMClient, title: str, context: str, entity: str) -> SectionOutput:
    """调 LLM 生成单节。LLM 失败 → 数据不足兜底。"""
    prompt = f"研究对象：{entity}\n本节标题：{title}\n检索素材：\n{context}\n请撰写「{title}」节。"
    try:
        return await llm.complete_json(
            prompt, SectionOutput, system=_SYSTEM, model=get_settings().MODEL_PRO
        )
    except LLMError as e:
        logger.warning(f"节生成 LLM 失败({title}): {e.error_code}")
        return SectionOutput(content="数据不足：LLM 生成失败。", citations=[])


# ===== 惰性依赖解析（运行时；测试注入）=====
_db: Database | None = None


def set_dependencies(db: Database | None = None) -> None:
    """注入 db（测试用）。None 不覆盖。"""
    global _db
    if db is not None:
        _db = db


def reset_dependencies() -> None:
    global _db
    _db = None


async def _db_dep() -> Database:
    global _db
    if _db is None:
        _db = Database(get_settings().DB_PATH)
        await _db.init()
    return _db


def _llm_dep() -> LLMClient:
    from app.infra.llm import get_llm

    return get_llm(get_settings())
