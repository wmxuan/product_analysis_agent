"""跨模块共享的 Pydantic 数据模型。

统一规则：跨模块共享的 Pydantic 模型一律放本文件（app/models.py），
仅模块内部使用的模型留在各自模块内。M2 起的 ChunkScore/KnowledgeHit/
ToolSpec/ToolResult 等也照此放这里。

本文件含：数据库六张表实体（Task/Source/Chunk/Note/Report/Feedback）+
SearchResult。对应 PRD §3.3 状态机 / §5 知识库。M4 的 app/schemas 将在此
基础上扩展对外 API 契约。
"""

from __future__ import annotations

from datetime import datetime, timezone

from pydantic import BaseModel, Field


def now_iso() -> str:
    """当前 UTC 时间 ISO 字符串（建表/更新时间戳统一格式）。"""
    return datetime.now(timezone.utc).isoformat()


# ===== 数据库实体 =====


class Task(BaseModel):
    """一次竞品研究任务（对应 tasks 表）。"""

    id: str
    topic: str
    entity: str | None = None
    category: str | None = None
    depth: str = "standard"
    status: str = "PENDING"
    search_budget: int | None = None
    max_steps: int | None = None
    current_round: int = 1
    searches_done: int = 0
    created_at: str = ""
    updated_at: str = ""
    deleted: int = 0


class Source(BaseModel):
    """抓取来源（对应 sources 表）。status: fetched|failed|duplicate。"""

    id: int | None = None
    task_id: str
    url: str
    title: str | None = None
    status: str = "fetched"
    chunk_count: int = 0
    fetched_at: str | None = None


class Chunk(BaseModel):
    """文本块 + 向量（对应 chunks 表）。embedding 在 DB 存为 JSON 字符串。"""

    id: int | None = None
    task_id: str
    source_id: int
    content: str
    embedding: list[float] = Field(default_factory=list)
    source_url: str
    is_confirmed: int = 0


class Note(BaseModel):
    """Agent 工作记忆便签（对应 notes 表）。"""

    id: int | None = None
    task_id: str
    content: str
    created_at: str | None = None


class Report(BaseModel):
    """研究报告（对应 reports 表）。sections=6 节 JSON，coverage={step: 0-100}。"""

    id: int | None = None
    task_id: str
    sections: list = Field(default_factory=list)
    coverage: dict = Field(default_factory=dict)
    status: str = "draft"  # draft | confirmed
    version: int = 1
    researched_at: str | None = None
    volatility: str | None = None
    freshness_status: str = "unknown"  # fresh | stale | unknown


class Feedback(BaseModel):
    """用户对报告的修改意见（对应 feedbacks 表）。"""

    id: int | None = None
    task_id: str
    message: str
    round: int | None = None
    created_at: str | None = None


# ===== 搜索结果（infra 内部复用，供真实/mock 适配器共享）=====


class SearchResult(BaseModel):
    """单条搜索结果。snippet 截断至 200 字。"""

    title: str
    url: str
    snippet: str


# ===== M2 Agent 共享模型（跨模块共享，统一放此）=====
class ToolSpec(BaseModel):
    """工具规格（executor 按 name 调用 + 供 LLM 决策参考）。"""

    name: str
    description: str
    parameters: dict = Field(default_factory=dict)  # 参数名 → 类型/描述
    returns: str = ""


class ToolResult(BaseModel):
    """工具执行结果。ok=False 时 error 描述原因。"""

    ok: bool
    data: dict = Field(default_factory=dict)
    error: str | None = None


class ChunkScore(BaseModel):
    """当前任务动态库检索命中块。"""

    content: str
    source_url: str
    score: float
    task_id: str = ""
    source_id: int | None = None


class KnowledgeHit(BaseModel):
    """长期记忆检索命中（confirmed 块 / 报告块）。

    is_report=True 表示命中历史报告切块（source_url=report://task_id）。
    version 在报告块时为 None（chunks 表未存版本，M3 可扩展）。
    """

    task_id: str
    content: str
    source_url: str
    score: float
    is_report: bool = False
    version: int | None = None


class QCResult(BaseModel):
    """引用质检结果（M6 评测复用）。"""

    ok: bool
    total_assertions: int = 0
    no_source_assertions: int = 0
    hallucination_rate: float = 0.0  # no_source / total
    issues: list = Field(default_factory=list)  # [{section, assertion}]
    citation_issues: list = Field(default_factory=list)  # 无效 URL 列表
