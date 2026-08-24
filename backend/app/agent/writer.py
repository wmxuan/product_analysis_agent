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
from app.models import KnowledgeHit, Report, now_iso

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
    "- 只基于「当前检索素材」内容作答，无依据不写（不得编造）\n"
    "- citations 必须是「当前检索素材」中出现过的 URL（不得引用历史知识参考的 URL）\n"
    "- 「历史知识参考」仅为待验证线索，不得直接作为事实或引用来源——所有关键断言必须被「当前检索素材」支撑\n"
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
        lines.append(
            "\n# 历史知识参考（仅作待验证线索，不得直接引用为事实；所有关键断言须被当前检索素材支撑）"
        )
        for h in base_hits:
            lines.append(f"[{h.source_url}] {h.content[:500]}")
    return "\n".join(lines)


def hits_is_entity_scoped(entity_norm: str, content: str, source_url: str) -> bool:
    """判断单条素材是否与 entity 有关（离线规则，成本=O(len(strs))）。

    entity_norm 已做 lower+去空格；content/source_url 忽略大小写/空格/破折号做同样归一。
    三者任一命中 → 视为相关。
    """
    if not entity_norm:
        return True

    def _norm(s: str) -> str:
        return s.lower().replace(" ", "").replace("-", "").replace("_", "")

    return entity_norm in _norm(content) or entity_norm in _norm(source_url or "")


def _score_coverage(citations: list[str], content: str, entity: str) -> int:
    """r4: 节覆盖度分层评分。

    cites=0 → 0（必定「数据不足」）
    cites=1 且 content 长度短或不提及 entity → 40
    cites=1 且有实体提及且长度 ≥ 200 → 80
    cites≥2 且长度 ≥ 300 且实体提及 → 100
    """
    n = len(citations or [])
    if n == 0:
        return 0
    content_len = len(content or "")
    mention = entity.lower() in (content or "").lower()
    if n >= 2 and content_len >= 300 and mention:
        return 100
    if n == 1 and content_len >= 200 and mention:
        return 80
    return 40


async def write_report(
    task_id: str,
    coverage: dict,
    base_hits: list[KnowledgeHit] | None = None,
    db: Database | None = None,
    llm: LLMClient | None = None,
    embedding: EmbeddingClient | None = None,
    incremental_sections: list[int] | None = None,
    sink: object | None = None,
) -> Report:
    """生成 6 节报告。incremental_sections 指定重写节（默认全 6 节）。

    - db/llm/embedding 缺省惰性解析（运行时；测试/check 注入）
    - 逐节检索当前动态库 → LLM 生成 → 引用校验 → 组装
    - 无素材节标注「数据不足」
    - 有 sink 时逐节 emit section 事件（前端 draft 拼装 UI）
    """
    db = db or await _db_dep()
    llm = llm or _llm_dep()
    embedding = embedding or get_embedding(get_settings())

    task = await db.get_task(task_id)
    entity = (task.entity or task.topic) if task else task_id
    entity_norm = entity.lower().replace(" ", "")  # 相关性匹配用的归一化 entity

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

    # 增量重写专属：搜索结果可能与 entity 无关（用户关键词太泛）→
    # 按 hits.content/source_url/title（如有）归一化后是否包含 entity 过滤
    # 不相关 → 写「数据不足 素材与XX无关」，避免把美的/格力空调数据写进 TraeCode
    def _hit_relevant(h) -> bool:
        if hits_is_entity_scoped(entity_norm, getattr(h, "content", ""), getattr(h, "source_url", "")):
            return True
        return False

    for idx in target:
        template = SECTION_TEMPLATE[idx]
        query = f"{entity} {template['query_hint']}"
        hits = await rag.search_current(task_id, query, top_k=5, embedding=embedding, db=db)
        # r3: 相关性过滤（增量或 feedback 场景生效）
        if incremental_sections and hits:
            filtered = [h for h in hits if _hit_relevant(h)]
            if not filtered:
                # 全不相关：当素材不足
                base_rel = (
                    [h for h in (base_hits or []) if _hit_relevant(h)] if base_hits else []
                )
                hits = base_rel
            else:
                hits = filtered
                base_rel = [h for h in (base_hits or []) if _hit_relevant(h)] if base_hits else []
                base_hits = base_rel  # 后续 format_context 要用
        context = _format_context(hits, base_hits)

        if not hits and not base_hits:
            sections[idx - 1] = {
                "step": str(idx),
                "title": template["title"],
                "content": "数据不足：未检索到相关素材。",
                "citations": [],
                "insufficient": True,
            }
            new_coverage[str(idx)] = 0
            if sink is not None and getattr(sink, "emit", None):
                await sink.emit(task_id, {"type": "section", "section": sections[idx - 1]})
            continue

        section = await _gen_section(llm, template["title"], context, entity)
        # 引用校验：丢弃不在已抓来源集合中的 URL
        invalid = validate_source_urls(section.citations, list(source_urls))
        if invalid:
            logger.warning(f"节{idx} 丢弃无效引用: {invalid}")
            section = section.model_copy(
                update={"citations": [u for u in section.citations if u not in set(invalid)]}
            )
        section_obj = {
            "step": str(idx),
            "title": template["title"],
            "content": section.content,
            "citations": section.citations,
            "insufficient": not section.citations,
        }
        sections[idx - 1] = section_obj
        if sink is not None and getattr(sink, "emit", None):
            await sink.emit(task_id, {"type": "section", "section": section_obj})
        # r4: 覆盖度分层（cites=0 必须 0%；按引用数+内容长度 40/80/100）
        new_coverage[str(idx)] = _score_coverage(
            section_obj["citations"], section_obj["content"], entity
        )

    report = Report(
        task_id=task_id,
        sections=sections,
        coverage=new_coverage,
        status="draft",
        researched_at=now_iso(),  # 研究完成这一刻的时间戳：知识库卡片"研究于"显示来源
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
