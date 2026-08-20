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
    """新鲜度判断结果。verify_keywords 仅 verify 策略非空。"""

    strategy: Literal["reuse", "verify", "refresh"]
    hits: list[KnowledgeHit] = []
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
        return FreshnessDecision(
            strategy="reuse",
            hits=hits,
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
