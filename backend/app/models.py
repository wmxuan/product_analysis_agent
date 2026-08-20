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
    created_at: str = ""
    updated_at: str = ""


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
