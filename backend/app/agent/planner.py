"""搜索规划：生成关键词队列（覆盖六领域，depth 影响细度）。

ReAct 的「观察→再行动」：gaps 非空时优先补缺口领域。
LLM 返回空列表 → 兜底模板（entity + 评测/定价/功能/动态）。
"""

from __future__ import annotations

from pydantic import BaseModel

from app.infra.llm import LLMClient, LLMError

_DEFAULT_TEMPLATE = ["{entity} 评测", "{entity} 定价", "{entity} 功能", "{entity} 最新动态"]


class PlanError(Exception):
    """规划失败。"""

    def __init__(self, message: str, error_code: str = "parse") -> None:
        super().__init__(message)
        self.error_code = error_code


class Plan(BaseModel):
    """搜索关键词队列（≤6 个）。"""

    keywords: list[str]


def _build_system(entity: str, category: str, depth: str) -> str:
    return (
        "你是竞品研究规划师。为研究 "
        f"{entity}（{category}）生成搜索关键词：\n"
        "- 覆盖：产品定位/功能/定价/用户规模/竞品对比/最新动态\n"
        f"- depth={depth}：light 少而泛，deep 多而细\n"
        "- 含实体名，可带年份\n"
        "- 去重，过滤 <3 字符\n"
        '只输出 JSON：{"keywords": [...]}'
    )


async def build_plan(
    entity: str,
    category: str,
    depth: str,
    gaps: list[str] | None = None,
    llm: LLMClient | None = None,
) -> Plan:
    """生成 ≤6 个搜索关键词。LLM 空结果用兜底模板。"""
    prompt = f"entity={entity}, category={category}, depth={depth}"
    if gaps:
        prompt += f"\n优先补充以下缺口领域：{gaps}"
    try:
        plan = await llm.complete_json(
            prompt, Plan, system=_build_system(entity, category, depth), temperature=0.3
        )
    except LLMError as e:
        raise PlanError(f"规划失败: {e}", e.error_code) from e
    # 后处理：过滤过短 + 去重
    keywords = [k for k in plan.keywords if len(k) >= 3]
    seen: set[str] = set()
    deduped: list[str] = []
    for k in keywords:
        if k not in seen:
            seen.add(k)
            deduped.append(k)
    if not deduped:  # 兜底
        deduped = [t.format(entity=entity) for t in _DEFAULT_TEMPLATE]
    return Plan(keywords=deduped[:6])
