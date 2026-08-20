"""引用质检：报告引用完整性检查（幻觉防线之一）。

- check_citations：遍历每节，提取事实性断言，判断是否有有效引用（URL 在 sources 表）
- validate_source_urls：纯函数，URL 是否在已抓来源集合（M6 评测复用）
- LLM 失败保守处理：整节视为 1 断言（宁严勿松）
"""

from __future__ import annotations

from pydantic import BaseModel

from app.infra.db import Database
from app.infra.llm import LLMClient, LLMError
from app.models import QCResult

_HALLUCINATION_THRESHOLD = 0.05  # PRD 幻觉率底线 5%


class _Assertions(BaseModel):
    """LLM 提取的事实性断言列表。"""

    assertions: list[str] = []


def validate_source_urls(citations: list[str], sources: list[str]) -> list[str]:
    """纯函数：返回不在 sources 集合中的 citation URL（无效引用）。M6 评测复用。"""
    sources_set = set(sources)
    return [u for u in citations if u not in sources_set]


async def check_citations(
    sections: list[dict],
    db: Database,
    llm: LLMClient | None = None,
    task_id: str | None = None,
) -> QCResult:
    """引用完整性检查。返回统计（幻觉率 = no_source_assertions / total_assertions）。

    注：指令原签名 (sections, db) 无法查 sources 表（db.get_sources 需 task_id），
    故加 task_id 可选参数；llm 可选，None 时整节视为 1 断言。
    """
    if not sections:
        return QCResult(ok=False, issues=[{"section": -1, "assertion": "sections 为空"}])

    sources: list[str] = []
    if task_id:
        srcs = await db.get_sources(task_id)
        sources = [s.url for s in srcs]

    total = 0
    no_source = 0
    issues: list = []
    citation_issues: list = []

    for i, sec in enumerate(sections):
        content = sec.get("content", "") if isinstance(sec, dict) else str(sec)
        cites = sec.get("citations", []) if isinstance(sec, dict) else []
        citation_issues.extend(validate_source_urls(cites, sources))
        has_valid_ref = bool(cites) and any(u in sources for u in cites)

        # 断言提取：有 llm 用 LLM；无 llm 或 LLM 失败 → 整节 1 断言（保守）
        assertions: list[str] = []
        if llm is not None and content:
            try:
                result = await llm.complete_json(
                    f"提取以下文本中的事实性断言（每条一句）：\n{content}",
                    _Assertions,
                    temperature=0.0,
                )
                assertions = result.assertions
            except LLMError:
                assertions = [content[:80]]  # 保守：整节视为 1 断言
        elif content:
            assertions = [content[:80]]

        for a in assertions:
            total += 1
            if not has_valid_ref:
                no_source += 1
                issues.append({"section": i, "assertion": a[:80]})

    rate = no_source / total if total else 0.0
    return QCResult(
        ok=rate <= _HALLUCINATION_THRESHOLD,
        total_assertions=total,
        no_source_assertions=no_source,
        hallucination_rate=rate,
        issues=issues,
        citation_issues=citation_issues,
    )
