"""新鲜度三策略（PRD §4.2 / §5.2）。

基于历史知识命中（KnowledgeHit）的报告时效性与维度波动性，
决定 REUSE / VERIFY / REFRESH：

- REUSE：历史报告新鲜且稳定 → 直接复用（零成本，跳到 WRITING）
- VERIFY：年龄可疑 → 增量核查易变维度（定价/功能），verify_keywords 交给 planner 补搜
- REFRESH：明显过期/无历史 → 旧报告为起点全面刷新

决策核心用启发式（有效期表）+ 报告 researched_at/volatility；
llm 可选，用于细化易变维度（M3 v1 启发式即可，llm 预留扩展点）。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel

from app.infra.db import Database
from app.infra.llm import LLMClient, LLMError
from app.models import KnowledgeHit

# 维度有效期（天）—— PRD §4.2：定价=30 / 功能=60 / 方法论=365
_DIM_TTL_DAYS: dict[str, int] = {"pricing": 30, "feature": 60, "methodology": 365}
# VERIFY 时建议核查的易变维度（供 planner 转 keyword）
_VOLATILE_DIMS: list[str] = ["定价", "最新功能", "最新动态"]


class FreshnessDecision(BaseModel):
    """新鲜度判断结果。
    - reuse_keywords：REUSE 时非空，旧报告逐段验证清单
    - verify_keywords：VERIFY 时非空，易变维度核查清单
    """

    strategy: Literal["reuse", "verify", "refresh"]
    hits: list[KnowledgeHit] = []
    reuse_keywords: list[str] = []
    verify_keywords: list[str] = []
    reason: str = ""


def _age_days(researched_at: str | None) -> float | None:
    """报告年龄（天）。researched_at 缺失/非法返回 None（视为很新）。"""
    if not researched_at:
        return None
    try:
        dt = datetime.fromisoformat(researched_at)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    age = (datetime.now(timezone.utc) - dt).total_seconds() / 86400.0
    return max(0.0, age)


async def evaluate(
    hits: list[KnowledgeHit],
    db: Database,
    llm: LLMClient | None = None,
) -> FreshnessDecision:
    """评估新鲜度策略。

    - 无命中 → refresh
    - 仅 chunk 命中（无完整报告块）→ refresh（缺整体基线）
    - 报告块命中：按年龄 + volatility 决策
    """
    if not hits:
        return FreshnessDecision(strategy="refresh", reason="无历史知识可用，全面刷新")

    report_hits = [h for h in hits if h.is_report]
    if not report_hits:
        return FreshnessDecision(strategy="refresh", hits=hits, reason="无历史报告整体，全面刷新")

    # 取相似度最高的报告块
    top = max(report_hits, key=lambda h: h.score)
    report = await db.get_report(top.task_id)
    if report is None:
        return FreshnessDecision(strategy="refresh", hits=hits, reason="历史报告已删除，全面刷新")

    # 报告已标 stale → 强制 refresh（人工/系统标记的过期结论，不再进入 reuse/verify）
    if (report.freshness_status or "").lower() == "stale":
        return FreshnessDecision(
            strategy="refresh", hits=hits, reason="历史报告已标 stale，全面刷新"
        )

    age = _age_days(report.researched_at)
    volatility = (report.volatility or "unknown").lower()

    # llm 细化易变维度（可选；失败兜底空，不阻塞决策）
    stale_dims: list[str] = []
    if llm is not None:
        try:
            stale_dims = await _assess_stale_dims(llm, top.content, age, volatility)
        except LLMError:
            stale_dims = []

    # REUSE：定价维度有效期内且波动性低/未知
    if (age is None or age <= _DIM_TTL_DAYS["pricing"]) and volatility in (
        "",
        "low",
        "unknown",
    ):
        reuse_kw = _build_reuse_keywords(report.sections)
        return FreshnessDecision(
            strategy="reuse",
            hits=hits,
            reuse_keywords=reuse_kw,
            reason=f"报告 {age or 0:.0f} 天内且波动性低（{volatility}）",
        )

    # VERIFY：功能维度有效期内（年龄可疑）
    if age is None or age <= _DIM_TTL_DAYS["feature"]:
        kw = stale_dims or _VOLATILE_DIMS
        return FreshnessDecision(
            strategy="verify",
            hits=hits,
            verify_keywords=kw,
            reason=f"年龄可疑（{age or 0:.0f} 天），增量核查易变维度",
        )

    # REFRESH：明显过期
    return FreshnessDecision(
        strategy="refresh", hits=hits, reason=f"明显过期（{age or 0:.0f} 天），全面刷新"
    )


def _build_reuse_keywords(sections: list) -> list[str]:
    """基于旧报告 sections 生成逐段验证关键词清单（REUSE 策略用）。

    对每份节：
    - 有 title → 生成「{title} 最新验证」
    - content 中如含数字（价格/用户数/比例等）→ 额外生成「{title} 关键数字核实」
    - 末尾统一追加「最新版本 / 最新定价 / 最新动态」三条基础核查
    返回去重、≤10 条（planner build_plan gap 上限约 6，超的会被 LLM 压缩）
    """
    kws: list[str] = []
    import re

    for sec in sections:
        if not isinstance(sec, dict):
            continue
        title = sec.get("title") or ""
        if not title:
            continue
        kws.append(f"{title} 最新验证")
        content = sec.get("content") or ""
        if re.search(r"\d+\.?\d*", str(content)):
            kws.append(f"{title} 关键数字核实")
    # 基础核查（易变维度）
    for item in _VOLATILE_DIMS:
        if item not in kws:
            kws.append(item)
    # 去重（保留顺序）
    seen: set[str] = set()
    deduped: list[str] = []
    for k in kws:
        if k not in seen:
            seen.add(k)
            deduped.append(k)
    return deduped[:10]


async def filter_fresh_hits(
    hits: list[KnowledgeHit],
    db: Database,
    max_age_days: int = 60,
) -> list[KnowledgeHit]:
    """过滤过时的非报告 chunk——超期或所属报告标 stale 的不喂 writer。

    报告块（is_report=True）保留：其时效由 freshness strategy 决策（reuse/verify/refresh），
    不在此重复过滤。非报告 chunk 无独立时间字段（chunks 表无 created_at），用所属任务
    report.researched_at 算年龄、freshness_status 判 stale；查不到 report（researched_at
    为 None）保守保留（视为很新，不误剔）。

    max_age_days 默认 60（对齐 feature 维度有效期；知识块是素材，过期则可能误导写作）。
    """
    out: list[KnowledgeHit] = []
    for h in hits:
        if h.is_report:
            out.append(h)
            continue
        report = await db.get_report(h.task_id)
        if report is None:
            out.append(h)  # 查不到所属报告，保守保留
            continue
        if (report.freshness_status or "").lower() == "stale":
            continue  # 所属报告已标 stale，chunk 视为同 stale → 剔除
        age = _age_days(report.researched_at)
        if age is not None and age > max_age_days:
            continue  # 超期 → 剔除
        out.append(h)
    return out


class _StaleAssessment(BaseModel):
    """LLM 评估的过期维度（定价/功能/方法论）。"""

    stale_dimensions: list[str] = []


async def _assess_stale_dims(
    llm: LLMClient, content: str, age: float | None, volatility: str
) -> list[str]:
    """调用 LLM 评估哪些维度可能过期。返回维度中文名（定价/功能/方法论）。"""
    prompt = (
        f"历史报告摘要：{content[:500]}\n"
        f"报告年龄：{age or 0:.0f} 天；波动性：{volatility}\n"
        "判断哪些维度可能过期（定价/功能/方法论）。"
    )
    result = await llm.complete_json(prompt, _StaleAssessment, temperature=0.0)
    return result.stale_dimensions
