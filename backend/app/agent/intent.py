"""意图识别：从用户输入提取研究对象/类型/深度。

- entity 空 → need_input=True（前端补问）
- category 空不阻塞（默认「一般产品」）
- depth 由正则识别深度词（快速/概览→light，深度/尽调→deep），无则 standard
- 多主体取第一个（v1 仅支持单主体，US-20 前行为）
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel

from app.infra.llm import LLMClient, LLMError


class IntentError(Exception):
    """意图解析失败。"""

    def __init__(self, message: str, error_code: str = "parse") -> None:
        super().__init__(message)
        self.error_code = error_code


class Intent(BaseModel):
    """研究对象/类型/深度。"""

    entity: str
    category: str
    depth: Literal["light", "standard", "deep"] = "standard"


class IntentResult(BaseModel):
    """意图解析结果。need_input=True 表示信息不足需前端补问。"""

    intent: Intent | None = None
    need_input: bool = False
    missing_fields: list[str] = []


_DEPTH_LIGHT = re.compile(r"快速|大概|简单|概览|粗略|了解一下|介绍")
_DEPTH_DEEP = re.compile(r"深度|尽调|详细|深入|深挖|分析")

_SYSTEM = (
    "你是竞品研究意图解析器。从用户输入提取：\n"
    "- entity：研究对象（产品/公司名）\n"
    "- category：类型判断（如「AI Agent 平台」）\n"
    "- depth：研究深度（light/standard/deep）\n"
    "规则：多个主体时只取第一个（v1 仅支持单主体）。只输出 JSON。"
)


def _detect_depth(text: str) -> str | None:
    """从输入识别深度词（覆盖 LLM 返回，使深度可控）。"""
    if _DEPTH_DEEP.search(text):
        return "deep"
    if _DEPTH_LIGHT.search(text):
        return "light"
    return None


async def parse_intent(text: str, llm: LLMClient) -> IntentResult:
    """解析用户输入。空输入或 entity 空 → need_input=True。LLM 失败抛 IntentError。"""
    if not text or not text.strip():
        return IntentResult(intent=None, need_input=True, missing_fields=["entity"])
    depth_hint = _detect_depth(text)
    try:
        intent = await llm.complete_json(
            f"用户输入：{text}", Intent, system=_SYSTEM, temperature=0.0
        )
    except LLMError as e:
        raise IntentError(f"意图解析失败: {e}", e.error_code) from e
    if not intent.entity:
        return IntentResult(intent=intent, need_input=True, missing_fields=["entity"])
    if not intent.category:
        intent.category = "一般产品"
    if depth_hint:
        intent.depth = depth_hint
    return IntentResult(intent=intent, need_input=False, missing_fields=[])
