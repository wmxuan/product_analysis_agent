"""SQLite（WAL）六张表 + CRUD。

表结构严格对齐 PRD §3.3 状态机 / §5 知识库。余弦相似度 Python 手写
（数据量万级，无需向量库——这是产品决策）。连接：aiosqlite 单连接 + 锁，
本地单机够用。
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import sqlite3
from typing import Any

import aiosqlite

from app.models import Chunk, Feedback, Note, Report, Source, Task, now_iso

# ===== 建表 DDL（初始化时执行，IF NOT EXISTS 幂等）=====
_DDL = """
CREATE TABLE IF NOT EXISTS tasks (
  id TEXT PRIMARY KEY, topic TEXT NOT NULL,
  entity TEXT, category TEXT, depth TEXT DEFAULT 'standard',
  status TEXT NOT NULL DEFAULT 'PENDING',
  search_budget INTEGER, max_steps INTEGER,
  current_round INTEGER DEFAULT 1,
  searches_done INTEGER DEFAULT 0,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sources (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id TEXT NOT NULL, url TEXT NOT NULL UNIQUE,
  title TEXT, status TEXT DEFAULT 'fetched',
  chunk_count INTEGER DEFAULT 0, fetched_at TEXT
);
CREATE TABLE IF NOT EXISTS chunks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id TEXT NOT NULL, source_id INTEGER NOT NULL,
  content TEXT NOT NULL, embedding TEXT NOT NULL,
  source_url TEXT NOT NULL, is_confirmed INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS notes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id TEXT NOT NULL, content TEXT NOT NULL, created_at TEXT
);
CREATE TABLE IF NOT EXISTS reports (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id TEXT NOT NULL UNIQUE,
  sections TEXT NOT NULL,
  coverage TEXT NOT NULL,
  status TEXT DEFAULT 'draft',
  version INTEGER DEFAULT 1,
  researched_at TEXT, volatility TEXT, freshness_status TEXT DEFAULT 'unknown'
);
CREATE TABLE IF NOT EXISTS feedbacks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id TEXT NOT NULL, message TEXT NOT NULL,
  round INTEGER, created_at TEXT
);
CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY, value TEXT, updated_at TEXT
);
"""

# update_task 允许更新的字段白名单（防 SQL 注入）
_TASK_FIELDS = {
    "topic",
    "entity",
    "category",
    "depth",
    "status",
    "search_budget",
    "max_steps",
    "current_round",
    "searches_done",
}


def _cosine(a: list[float], b: list[float]) -> float:
    """余弦相似度。任一为空或零向量返回 0.0。"""
    if not a or not b:
        return 0.0
    dot = 0.0
    for x, y in zip(a, b, strict=False):
        dot += x * y
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


class Database:
    """SQLite 数据库（WAL + 单连接 + 异步锁）。"""

    def __init__(self, path: str) -> None:
        self.path = path
        self._conn: aiosqlite.Connection | None = None
        self._lock = asyncio.Lock()

    # ===== 生命周期 =====
    async def init(self) -> None:
        """建表 + WAL + 打开连接。"""
        d = os.path.dirname(self.path)
        if d:
            os.makedirs(d, exist_ok=True)
        self._conn = await aiosqlite.connect(self.path)
        self._conn.row_factory = sqlite3.Row  # 使 fetchall() 返回 Row，支持 dict(row)
        await self._conn.execute("PRAGMA journal_mode=WAL")
        await self._conn.execute("PRAGMA foreign_keys=ON")
        await self._conn.executescript(_DDL)
        await self._conn.commit()

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    # ===== tasks =====
    async def create_task(
        self, topic: str, entity: str | None, category: str | None, depth: str = "standard"
    ) -> Task:
        import uuid

        task = Task(
            id=uuid.uuid4().hex,
            topic=topic,
            entity=entity,
            category=category,
            depth=depth,
            created_at=now_iso(),
            updated_at=now_iso(),
        )
        async with self._lock:
            await self._conn.execute(
                """INSERT INTO tasks
                   (id, topic, entity, category, depth, status, current_round,
                    created_at, updated_at)
                   VALUES (?,?,?,?,?, 'PENDING', 1, ?,?)""",
                (
                    task.id,
                    task.topic,
                    task.entity,
                    task.category,
                    task.depth,
                    task.created_at,
                    task.updated_at,
                ),
            )
            await self._conn.commit()
        return task

    async def get_task(self, task_id: str) -> Task | None:
        async with self._lock:
            cur = await self._conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,))
            row = await cur.fetchone()
        return Task(**dict(row)) if row else None

    async def update_task(self, task_id: str, **fields: Any) -> None:
        """更新任务字段（白名单过滤）。自动刷新 updated_at。"""
        valid = {k: v for k, v in fields.items() if k in _TASK_FIELDS}
        if not valid:
            return
        valid["updated_at"] = now_iso()
        sets = ", ".join(f"{k}=?" for k in valid)
        params = list(valid.values()) + [task_id]
        async with self._lock:
            await self._conn.execute(f"UPDATE tasks SET {sets} WHERE id=?", params)
            await self._conn.commit()

    async def list_tasks(self, limit: int = 50) -> list[Task]:
        async with self._lock:
            cur = await self._conn.execute(
                "SELECT * FROM tasks ORDER BY created_at DESC LIMIT ?", (limit,)
            )
            rows = await cur.fetchall()
        return [Task(**dict(r)) for r in rows]

    # ===== sources =====
    async def insert_source(
        self, task_id: str, url: str, title: str | None = None
    ) -> Source | None:
        """插入来源；URL UNIQUE 冲突返回 None（已存在）。"""
        src = Source(task_id=task_id, url=url, title=title, fetched_at=now_iso())
        try:
            async with self._lock:
                cur = await self._conn.execute(
                    """INSERT INTO sources (task_id, url, title, status, fetched_at)
                       VALUES (?,?,?, 'fetched',?)""",
                    (task_id, url, title, src.fetched_at),
                )
                await self._conn.commit()
                src.id = cur.lastrowid
            return src
        except aiosqlite.IntegrityError:
            return None  # URL 已存在

    async def get_sources(self, task_id: str) -> list[Source]:
        async with self._lock:
            cur = await self._conn.execute(
                "SELECT * FROM sources WHERE task_id=? ORDER BY id", (task_id,)
            )
            rows = await cur.fetchall()
        return [Source(**dict(r)) for r in rows]

    async def has_url(self, task_id: str, url: str) -> bool:
        """防重复抓：该任务下是否已有此 URL。"""
        async with self._lock:
            cur = await self._conn.execute(
                "SELECT 1 FROM sources WHERE task_id=? AND url=?", (task_id, url)
            )
            row = await cur.fetchone()
        return row is not None

    # ===== chunks =====
    async def insert_chunks(self, chunks: list[Chunk]) -> int:
        """批量插入；embedding 空列表跳过；返回实际插入数。"""
        rows = [
            (
                c.task_id,
                c.source_id,
                c.content,
                json.dumps(c.embedding),
                c.source_url,
                c.is_confirmed,
            )
            for c in chunks
            if c.embedding
        ]
        if not rows:
            return 0
        async with self._lock:
            await self._conn.executemany(
                """INSERT INTO chunks
                   (task_id, source_id, content, embedding, source_url, is_confirmed)
                   VALUES (?,?,?,?,?,?)""",
                rows,
            )
            # 回填 source.chunk_count
            for c in chunks:
                if c.embedding and c.source_id:
                    await self._conn.execute(
                        "UPDATE sources SET chunk_count = chunk_count + 1 WHERE id=?",
                        (c.source_id,),
                    )
            await self._conn.commit()
        return len(rows)

    async def search_chunks(
        self, task_id: str, query_vec: list[float] | None = None, limit: int = 10
    ) -> list[Chunk]:
        """当前任务动态库检索。有 query_vec 时按余弦排序，否则返回全部。"""
        async with self._lock:
            cur = await self._conn.execute("SELECT * FROM chunks WHERE task_id=?", (task_id,))
            rows = await cur.fetchall()
        chunks = [Chunk(**{**dict(r), "embedding": json.loads(dict(r)["embedding"])}) for r in rows]
        if query_vec is not None:
            chunks.sort(key=lambda c: _cosine(query_vec, c.embedding), reverse=True)
        return chunks[:limit]

    async def search_knowledge(
        self, query_vec: list[float], top_k: int = 5, exclude_task: str | None = None
    ) -> list[Chunk]:
        """跨任务检索已确认块（长期记忆）。"""
        async with self._lock:
            if exclude_task:
                cur = await self._conn.execute(
                    "SELECT * FROM chunks WHERE is_confirmed=1 AND task_id!=?",
                    (exclude_task,),
                )
            else:
                cur = await self._conn.execute("SELECT * FROM chunks WHERE is_confirmed=1")
            rows = await cur.fetchall()
        chunks = [Chunk(**{**dict(r), "embedding": json.loads(dict(r)["embedding"])}) for r in rows]
        chunks.sort(key=lambda c: _cosine(query_vec, c.embedding), reverse=True)
        return chunks[:top_k]

    async def count_chunks(self, task_id: str) -> int:
        """该任务的块数（供 tools.db_upsert 统计 total，避免大 limit 查询）。"""
        async with self._lock:
            cur = await self._conn.execute(
                "SELECT COUNT(*) FROM chunks WHERE task_id=?", (task_id,)
            )
            row = await cur.fetchone()
        return int(row[0]) if row else 0

    async def mark_confirmed(self, task_id: str) -> int:
        """置该任务全部 chunks is_confirmed=1，返回更新数。"""
        async with self._lock:
            cur = await self._conn.execute(
                "UPDATE chunks SET is_confirmed=1 WHERE task_id=?", (task_id,)
            )
            await self._conn.commit()
            return cur.rowcount

    # ===== notes =====
    async def insert_note(self, task_id: str, content: str) -> None:
        async with self._lock:
            await self._conn.execute(
                "INSERT INTO notes (task_id, content, created_at) VALUES (?,?,?)",
                (task_id, content, now_iso()),
            )
            await self._conn.commit()

    async def get_notes(self, task_id: str) -> list[Note]:
        async with self._lock:
            cur = await self._conn.execute(
                "SELECT * FROM notes WHERE task_id=? ORDER BY id", (task_id,)
            )
            rows = await cur.fetchall()
        return [Note(**dict(r)) for r in rows]

    # ===== reports =====
    async def upsert_report(self, report: Report) -> None:
        """version 递增：已存在则 version+1 更新，否则插入 version=1。"""
        async with self._lock:
            cur = await self._conn.execute(
                "SELECT version FROM reports WHERE task_id=?", (report.task_id,)
            )
            row = await cur.fetchone()
            if row:
                version = int(row["version"]) + 1
                await self._conn.execute(
                    """UPDATE reports SET sections=?, coverage=?, status=?, version=?,
                       researched_at=?, volatility=?, freshness_status=? WHERE task_id=?""",
                    (
                        json.dumps(report.sections),
                        json.dumps(report.coverage),
                        report.status,
                        version,
                        report.researched_at,
                        report.volatility,
                        report.freshness_status,
                        report.task_id,
                    ),
                )
            else:
                await self._conn.execute(
                    """INSERT INTO reports
                       (task_id, sections, coverage, status, version, researched_at,
                        volatility, freshness_status)
                       VALUES (?,?,?,?,?,?,?,?)""",
                    (
                        report.task_id,
                        json.dumps(report.sections),
                        json.dumps(report.coverage),
                        report.status,
                        report.version,
                        report.researched_at,
                        report.volatility,
                        report.freshness_status,
                    ),
                )
            await self._conn.commit()

    async def get_report(self, task_id: str, version: int | None = None) -> Report | None:
        async with self._lock:
            # task_id UNIQUE，至多一行；version 仅作记录/校验
            cur = await self._conn.execute("SELECT * FROM reports WHERE task_id=?", (task_id,))
            row = await cur.fetchone()
        if not row:
            return None
        d = dict(row)
        r = Report(
            id=d["id"],
            task_id=d["task_id"],
            sections=json.loads(d["sections"]),
            coverage=json.loads(d["coverage"]),
            status=d["status"],
            version=d["version"],
            researched_at=d["researched_at"],
            volatility=d["volatility"],
            freshness_status=d["freshness_status"],
        )
        if version is not None and r.version != version:
            return None
        return r

    async def get_report_by_id(self, report_id: int) -> Report | None:
        """按 reports.id 查报告（refresh_report_id 存在性校验 / mark-stale 用）。"""
        async with self._lock:
            cur = await self._conn.execute("SELECT * FROM reports WHERE id=?", (report_id,))
            row = await cur.fetchone()
        if not row:
            return None
        d = dict(row)
        return Report(
            id=d["id"],
            task_id=d["task_id"],
            sections=json.loads(d["sections"]),
            coverage=json.loads(d["coverage"]),
            status=d["status"],
            version=d["version"],
            researched_at=d["researched_at"],
            volatility=d["volatility"],
            freshness_status=d["freshness_status"],
        )

    async def update_freshness(self, task_id: str, status: str) -> None:
        async with self._lock:
            await self._conn.execute(
                "UPDATE reports SET freshness_status=? WHERE task_id=?", (status, task_id)
            )
            await self._conn.commit()

    async def update_report_freshness_by_report_id(self, report_id: int, status: str) -> bool:
        """按 reports.id 更新 freshness_status。返回是否命中行（False → 报告不存在）。

        幂等：已为该 status 时仍返回 True（UPDATE 命中行即 True）。
        """
        async with self._lock:
            cur = await self._conn.execute(
                "UPDATE reports SET freshness_status=? WHERE id=?", (status, report_id)
            )
            await self._conn.commit()
            return cur.rowcount > 0

    async def update_report_status(self, task_id: str, status: str) -> None:
        """更新报告状态（confirmed/draft）不递增 version（确认非新研究版本）。"""
        async with self._lock:
            await self._conn.execute(
                "UPDATE reports SET status=? WHERE task_id=?", (status, task_id)
            )
            await self._conn.commit()

    async def list_confirmed_reports(self, limit: int = 50) -> list[dict]:
        """confirmed 报告列表（知识库页用），join tasks 取 topic/entity。

        按 researched_at 倒序（None 排后）。返回 dict 列表（含 report_id/task_id/
        topic/researched_at/version/freshness_status/coverage）。
        """
        async with self._lock:
            cur = await self._conn.execute(
                """SELECT r.id AS report_id, r.task_id, r.researched_at,
                          r.version, r.freshness_status, r.coverage,
                          t.topic, t.entity
                   FROM reports r JOIN tasks t ON r.task_id = t.id
                   WHERE r.status='confirmed'
                   ORDER BY COALESCE(r.researched_at, '') DESC, r.id DESC
                   LIMIT ?""",
                (limit,),
            )
            rows = await cur.fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["coverage"] = json.loads(d.get("coverage") or "{}")
            except (TypeError, ValueError):
                d["coverage"] = {}
            out.append(d)
        return out

    # ===== feedbacks =====
    async def insert_feedback(self, task_id: str, message: str, round: int | None = None) -> None:
        async with self._lock:
            await self._conn.execute(
                "INSERT INTO feedbacks (task_id, message, round, created_at) VALUES (?,?,?,?)",
                (task_id, message, round, now_iso()),
            )
            await self._conn.commit()

    async def get_feedbacks(self, task_id: str) -> list[Feedback]:
        async with self._lock:
            cur = await self._conn.execute(
                "SELECT * FROM feedbacks WHERE task_id=? ORDER BY id", (task_id,)
            )
            rows = await cur.fetchall()
        return [Feedback(**dict(r)) for r in rows]

    # ===== settings（M6 设置 API 持久化，data 卷）=====
    async def get_setting(self, key: str) -> str | None:
        async with self._lock:
            cur = await self._conn.execute(
                "SELECT value FROM settings WHERE key=?", (key,)
            )
            row = await cur.fetchone()
        return row["value"] if row else None

    async def upsert_setting(self, key: str, value: str) -> None:
        async with self._lock:
            await self._conn.execute(
                "INSERT OR REPLACE INTO settings (key, value, updated_at) VALUES (?,?,?)",
                (key, value, now_iso()),
            )
            await self._conn.commit()

    async def get_all_settings(self) -> dict[str, str]:
        async with self._lock:
            cur = await self._conn.execute("SELECT key, value FROM settings")
            rows = await cur.fetchall()
        return {r["key"]: r["value"] for r in rows}
