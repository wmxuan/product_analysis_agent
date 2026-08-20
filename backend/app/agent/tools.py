"""工具注册表：6 个工具（薄封装 infra 层）。

工具函数签名固定（M3 executor 按 name 调用）；依赖通过 set_dependencies 注入
（测试/check 用）或惰性获取（运行时）。split_text 逻辑在 rag.py（切分属 RAG 预处理），
db_upsert 内部调用 rag.upsert_chunks，不重复实现。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Literal

from app.agent import rag
from app.infra.config import get_settings
from app.infra.db import Database
from app.infra.embedding import EmbeddingClient, get_embedding
from app.infra.search import SearchAdapter, get_search_adapter
from app.models import Report, ToolResult, ToolSpec

# 惰性单例依赖（可被 set_dependencies 注入替换）
_db: Database | None = None
_embedding: EmbeddingClient | None = None
_search: SearchAdapter | None = None


def set_dependencies(
    db: Database | None = None,
    embedding: EmbeddingClient | None = None,
    search: SearchAdapter | None = None,
) -> None:
    """注入依赖（测试/check 用）。任一为 None 不覆盖现有值。"""
    global _db, _embedding, _search
    if db is not None:
        _db = db
    if embedding is not None:
        _embedding = embedding
    if search is not None:
        _search = search


def reset_dependencies() -> None:
    """重置依赖（测试隔离）。"""
    global _db, _embedding, _search
    _db = _embedding = _search = None


async def _db_dep() -> Database:
    global _db
    if _db is None:
        _db = Database(get_settings().DB_PATH)
        await _db.init()
    return _db


def _embedding_dep() -> EmbeddingClient:
    global _embedding
    if _embedding is None:
        _embedding = get_embedding(get_settings())
    return _embedding


def _search_dep() -> SearchAdapter:
    global _search
    if _search is None:
        _search = get_search_adapter(get_settings())
    return _search


# ===== 6 个工具 =====
async def web_search(query: str, max_results: int = 10) -> ToolResult:
    """搜索引擎查询 → infra.search。"""
    try:
        adapter = _search_dep()
        results = await adapter.search(query, max_results)
        return ToolResult(
            ok=True,
            data={"results": [r.model_dump() for r in results], "count": len(results)},
        )
    except Exception as e:
        return ToolResult(ok=False, error=f"{type(e).__name__}: {e}")


async def web_fetch(url: str) -> ToolResult:
    """抓取网页正文 → infra.fetch。空正文返回 ok=False。"""
    try:
        from app.infra.fetch import fetch

        text = await fetch(url)
        if not text:
            return ToolResult(ok=False, error="empty content")
        return ToolResult(ok=True, data={"text": text, "url": url})
    except Exception as e:
        return ToolResult(ok=False, error=f"{type(e).__name__}: {e}")


async def db_upsert(task_id: str, content: str, source_url: str) -> ToolResult:
    """切分 → embedding → 入库。返回 {chunks: 插入数, total: 任务总块数}。

    embedding 失败由 rag 层处理（空向量块跳过），上层可降级跳过。
    """
    try:
        db = await _db_dep()
        emb = _embedding_dep()
        n = await rag.upsert_chunks(task_id, content, source_url, emb, db)
        total = await db.count_chunks(task_id)
        return ToolResult(ok=True, data={"chunks": n, "total": total})
    except Exception as e:
        return ToolResult(ok=False, error=f"{type(e).__name__}: {e}")


async def db_search(
    task_id: str,
    query: str,
    top_k: int = 5,
    scope: Literal["current", "knowledge"] = "current",
) -> ToolResult:
    """向量检索：current=本任务动态库；knowledge=跨任务长期记忆。"""
    try:
        db = await _db_dep()
        emb = _embedding_dep()
        if scope == "current":
            hits = await rag.search_current(task_id, query, top_k, emb, db)
            data = {"hits": [h.model_dump() for h in hits], "scope": "current"}
        else:
            hits = await rag.search_knowledge(query, top_k, emb, db, exclude_task=task_id)
            data = {"hits": [h.model_dump() for h in hits], "scope": "knowledge"}
        return ToolResult(ok=True, data=data)
    except Exception as e:
        return ToolResult(ok=False, error=f"{type(e).__name__}: {e}")


async def note_add(task_id: str, content: str) -> ToolResult:
    """工作记忆便签 → db.insert_note（截断 500）。"""
    try:
        db = await _db_dep()
        await db.insert_note(task_id, content[:500])
        return ToolResult(ok=True, data={"saved": True})
    except Exception as e:
        return ToolResult(ok=False, error=f"{type(e).__name__}: {e}")


async def report_write(
    task_id: str,
    section_index: int,
    title: str,
    content: str,
    citations: list[str],
) -> ToolResult:
    """写入报告某节暂存（draft，M3 writer 组装最终报告）。"""
    try:
        db = await _db_dep()
        report = await db.get_report(task_id)
        if report is None:
            report = Report(task_id=task_id, sections=[], coverage={}, status="draft")
        sections = list(report.sections)
        while len(sections) <= section_index:
            sections.append({})
        sections[section_index] = {"title": title, "content": content, "citations": citations}
        report.sections = sections
        await db.upsert_report(report)
        return ToolResult(
            ok=True,
            data={"section": section_index, "total_sections": len(sections)},
        )
    except Exception as e:
        return ToolResult(ok=False, error=f"{type(e).__name__}: {e}")


# ===== 注册表 =====
TOOL_SPECS: list[ToolSpec] = [
    ToolSpec(
        name="web_search",
        description="搜索引擎查询，返回标题/URL/摘要列表",
        parameters={"query": "str 搜索词", "max_results": "int 最多返回数（默认10）"},
        returns="{results, count}",
    ),
    ToolSpec(
        name="web_fetch",
        description="抓取网页正文（去噪，截断 8000 字符）",
        parameters={"url": "str 目标 URL"},
        returns="{text, url}",
    ),
    ToolSpec(
        name="db_upsert",
        description="抓取正文切分入库（向量检索准备）",
        parameters={"task_id": "str", "content": "str 正文", "source_url": "str 来源"},
        returns="{chunks: 插入数, total: 任务总块数}",
    ),
    ToolSpec(
        name="db_search",
        description="向量检索：current=本任务动态库，knowledge=跨任务长期记忆",
        parameters={"task_id": "str", "query": "str", "top_k": "int", "scope": "current|knowledge"},
        returns="{hits, scope}",
    ),
    ToolSpec(
        name="note_add",
        description="记录工作记忆（已查记录/中间结论）",
        parameters={"task_id": "str", "content": "str"},
        returns="{saved}",
    ),
    ToolSpec(
        name="report_write",
        description="写入报告某节暂存（draft）",
        parameters={
            "task_id": "str",
            "section_index": "int",
            "title": "str",
            "content": "str",
            "citations": "list[str]",
        },
        returns="{section, total_sections}",
    ),
]

TOOL_REGISTRY: dict[str, ToolSpec] = {s.name: s for s in TOOL_SPECS}

_TOOL_FUNCS: dict[str, Callable] = {
    "web_search": web_search,
    "web_fetch": web_fetch,
    "db_upsert": db_upsert,
    "db_search": db_search,
    "note_add": note_add,
    "report_write": report_write,
}


def get_tool(name: str) -> Callable:
    """按 name 返回工具实现函数。未知 name 抛 KeyError。"""
    if name not in _TOOL_FUNCS:
        raise KeyError(f"unknown tool: {name}")
    return _TOOL_FUNCS[name]
