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
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  deleted INTEGER NOT NULL DEFAULT 0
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
CREATE TABLE IF NOT EXISTS report_versions (
  task_id TEXT NOT NULL,
  version INTEGER NOT NULL,
  sections TEXT NOT NULL,
  coverage TEXT NOT NULL,
  status TEXT DEFAULT 'draft',
  researched_at TEXT,
  volatility TEXT,
  freshness_status TEXT DEFAULT 'unknown',
  saved_at TEXT NOT NULL,
  PRIMARY KEY (task_id, version)
);
CREATE TABLE IF NOT EXISTS task_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id TEXT NOT NULL,
  created_at TEXT NOT NULL,
  event_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_task_events_task_created ON task_events(task_id, created_at);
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

# coverage 键归一化：后端历史上用 "1"-"6"（writer.py SECTION_TEMPLATE 数字），
# 前端 COVERAGE_STEPS 用 background/solution/technology/decision/business/risk。
# 此处统一把数字键（str/int 都兼容）转成字符串键，前后端对齐。
_NUMERIC_STEP_MAP: dict[str, str] = {
    "1": "background",
    "2": "solution",
    "3": "technology",
    "4": "decision",
    "5": "business",
    "6": "risk",
}


def normalize_coverage_keys(raw: dict | None) -> dict:
    """把 coverage 从 {"1":100, ...} 或混合键统一转成 {background,solution,...} 字符串键。
    输入为 None → 返回 {}。非数字、非字符串键原样保留（以防后续扩展）。"""
    if not raw:
        return {}
    out: dict = {}
    for k, v in raw.items():
        sk = str(k)
        mapped = _NUMERIC_STEP_MAP.get(sk)
        key = mapped if mapped else sk
        try:
            out[key] = int(v)
        except (TypeError, ValueError):
            out[key] = 0
    return out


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
        """建表 + WAL + 打开连接 + 迁移（researched_at 历史兜底）。"""
        d = os.path.dirname(self.path)
        if d:
            os.makedirs(d, exist_ok=True)
        self._conn = await aiosqlite.connect(self.path)
        self._conn.row_factory = sqlite3.Row  # 使 fetchall() 返回 Row，支持 dict(row)
        await self._conn.execute("PRAGMA journal_mode=WAL")
        await self._conn.execute("PRAGMA foreign_keys=ON")
        await self._conn.executescript(_DDL)
        # 迁移1：report_versions.researched_at 为空 → 以自身 saved_at 兜底
        #        （版本快照的生成时刻就是当时的研究完成时刻，最贴近真实值）
        await self._conn.execute(
            """UPDATE report_versions
               SET researched_at = COALESCE(researched_at, saved_at)
               WHERE researched_at IS NULL"""
        )
        # 迁移2（关键修复）：reports 主表缺失某些任务，但 report_versions 有版本快照
        #   → 从 report_versions 最高版本 INSERT OR IGNORE 回 reports 主表，
        #     保证 get_report(version=None) 永远有数据，接口不报 404。
        # ⚠️ status 语义对齐 PRD §5.1：只有用户点过「确认定稿」(tasks.status=DONE)
        #    的报告才标 'confirmed' 进知识库；REVIEW 仍是 draft（待用户确认）。
        await self._conn.execute(
            """INSERT OR IGNORE INTO reports
                  (task_id, sections, coverage, status, version,
                   researched_at, volatility, freshness_status)
               SELECT v.task_id, v.sections, v.coverage,
                      CASE WHEN t.status = 'DONE' THEN 'confirmed' ELSE v.status END,
                      v.version, v.researched_at, v.volatility, v.freshness_status
               FROM report_versions v
               JOIN tasks t ON t.id = v.task_id
               WHERE v.version = (
                   SELECT MAX(v2.version) FROM report_versions v2 WHERE v2.task_id = v.task_id
               )"""
        )
        # 迁移3：reports.researched_at 为空 → 以版本快照.saved_at / tasks.updated_at 兜底，
        #        让知识库卡片"研究于"时间立刻可见，无需用户再触发一次 confirm。
        await self._conn.execute(
            """UPDATE reports
               SET researched_at = COALESCE(
                     researched_at,
                     (SELECT r2.saved_at FROM report_versions r2
                         WHERE r2.task_id = reports.task_id
                         ORDER BY r2.version DESC LIMIT 1),
                     (SELECT t.updated_at FROM tasks t WHERE t.id = reports.task_id)
                   )
               WHERE researched_at IS NULL"""
        )
        # 迁移4：reports.status 还停留在 'draft'，但 tasks 已到 DONE
        #   → 同步更新为 'confirmed'，使知识库 WHERE status='confirmed' 能命中这些报告。
        # ⚠️ 只认 DONE（用户点过确认定稿）；REVIEW 是"报告就绪但等用户审"，不应进知识库。
        await self._conn.execute(
            """UPDATE reports
               SET status='confirmed'
               WHERE status <> 'confirmed'
                 AND task_id IN (SELECT id FROM tasks WHERE status = 'DONE')"""
        )
        # 迁移5（修复历史脏数据）：把早期迁移逻辑误标的 REVIEW + confirmed 改回 draft。
        # 早期迁移2/迁移4 把 REVIEW 也当 confirmed，导致未点过确认定稿的报告混进知识库。
        # 现在收紧到只 DONE，必须把已存在的 REVIEW+confirmed 回退为 draft，
        # 让用户走正确的「详情页确认定稿」流程。
        await self._conn.execute(
            """UPDATE reports
               SET status='draft'
               WHERE status='confirmed'
                 AND task_id IN (SELECT id FROM tasks WHERE status <> 'DONE')"""
        )
        # 迁移6：tasks 增加 deleted 列（软删除）。executescript(_DDL) 对已存在表不加列，
        # 需 PRAGMA 判断后 ALTER（幂等：已有列则跳过）。
        cur = await self._conn.execute("PRAGMA table_info(tasks)")
        cols = [row[1] for row in await cur.fetchall()]
        if "deleted" not in cols:
            await self._conn.execute(
                "ALTER TABLE tasks ADD COLUMN deleted INTEGER NOT NULL DEFAULT 0"
            )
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

    async def list_tasks(
        self, limit: int = 50, *, exclude_done: bool = False
    ) -> list[Task]:
        """任务列表。

        Args:
          exclude_done: True → 排除已确认定稿(DONE)的任务，让任务列表页只显示
            "未落库"任务（进行中 / REVIEW / FAILED / CANCELLED）。
            DONE 任务通过知识库页（GET /knowledge/reports）查看。
        """
        sql = "SELECT * FROM tasks WHERE COALESCE(deleted,0)=0"
        if exclude_done:
            sql += " AND status <> 'DONE'"
        # 按 updated_at DESC（最近活跃优先；侧栏默认选中首条更合理），
        # updated_at 相同时回退到 created_at DESC。
        sql += " ORDER BY updated_at DESC, created_at DESC LIMIT ?"
        params: tuple = (limit,)
        async with self._lock:
            cur = await self._conn.execute(sql, params)
            rows = await cur.fetchall()
        return [Task(**dict(r)) for r in rows]

    async def soft_delete_task(self, task_id: str) -> bool:
        """软删除任务：置 deleted=1（不动 status/报告/chunks，数据全留，可恢复）。

        删除后 list_tasks / list_confirmed_reports / search_knowledge 三处均不再返回。
        WHERE 限定 deleted=0 → 对已删任务返回 False（幂等）。
        """
        async with self._lock:
            cur = await self._conn.execute(
                "UPDATE tasks SET deleted=1, updated_at=? WHERE id=? AND COALESCE(deleted,0)=0",
                (now_iso(), task_id),
            )
            await self._conn.commit()
            return cur.rowcount > 0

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
                    "SELECT * FROM chunks WHERE is_confirmed=1 AND task_id!=? "
                    "AND task_id NOT IN (SELECT id FROM tasks WHERE COALESCE(deleted,0)=1)",
                    (exclude_task,),
                )
            else:
                cur = await self._conn.execute(
                    "SELECT * FROM chunks WHERE is_confirmed=1 "
                    "AND task_id NOT IN (SELECT id FROM tasks WHERE COALESCE(deleted,0)=1)"
                )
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

    # ===== task_events（事件历史持久化，用于：broker 内存空时回放、UI 离线还原）=====
    async def insert_event(self, task_id: str, event: dict, created_at: str | None = None) -> None:
        """持久化一条事件。created_at 默认 now_iso。事件过大（> 512KB）不存。

        只用作 ProgressStream 回放；search_hit / hit_list 等超大字段会自然被 JSON dumps
        后判定过大跳过，不影响核心链路。
        """
        try:
            payload = json.dumps(event, ensure_ascii=False)
        except (TypeError, ValueError):
            return
        if len(payload) > 512 * 1024:
            return
        async with self._lock:
            await self._conn.execute(
                "INSERT INTO task_events (task_id, created_at, event_json) VALUES (?,?,?)",
                (task_id, created_at or now_iso(), payload),
            )
            await self._conn.commit()

    async def list_events(self, task_id: str, limit: int = 200) -> list[dict]:
        """返回指定任务最近 N 条事件（按 created_at 正序）。回放用。"""
        async with self._lock:
            cur = await self._conn.execute(
                f"""SELECT created_at, event_json FROM (
                        SELECT created_at, event_json FROM task_events
                        WHERE task_id=? ORDER BY id DESC LIMIT ?
                    ) ORDER BY created_at ASC""",
                (task_id, limit),
            )
            rows = await cur.fetchall()
        out: list[dict] = []
        for created_at, payload in rows:
            try:
                ev = json.loads(payload)
            except (TypeError, ValueError):
                continue
            if isinstance(ev, dict) and "created_at" not in ev:
                ev["created_at"] = created_at
            out.append(ev)
        return out

    async def get_notes(self, task_id: str) -> list[Note]:
        async with self._lock:
            cur = await self._conn.execute(
                "SELECT * FROM notes WHERE task_id=? ORDER BY id", (task_id,)
            )
            rows = await cur.fetchall()
        return [Note(**dict(r)) for r in rows]

    # ===== sources（DynamicLibrary UI 用）=====
    async def list_sources(self, task_id: str, limit: int = 100) -> list[dict]:
        """返回该任务抓取过的来源：id/url/title/status/chunk_count/fetched_at。
        按 fetched_at 倒序（None 排后）。
        """
        async with self._lock:
            cur = await self._conn.execute(
                """SELECT id, url, title, status, chunk_count, fetched_at
                   FROM sources
                   WHERE task_id=?
                   ORDER BY COALESCE(fetched_at,'') DESC, id DESC
                   LIMIT ?""",
                (task_id, limit),
            )
            rows = await cur.fetchall()
        return [dict(r) for r in rows]

    # ===== reports =====
    @staticmethod
    def _report_from_row(d: dict) -> Report:
        """从 reports 表行 dict 构造 Report。coverage 键统一归一化为字符串键。"""
        return Report(
            id=d["id"],
            task_id=d["task_id"],
            sections=json.loads(d["sections"]),
            coverage=normalize_coverage_keys(json.loads(d["coverage"])),
            status=d["status"],
            version=d["version"],
            researched_at=d["researched_at"],
            volatility=d["volatility"],
            freshness_status=d["freshness_status"],
        )

    async def upsert_report(self, report: Report) -> None:
        """version 递增：已存在则 version+1 更新，否则插入 version=1。

        同时在 report_versions 表 INSERT 一份该版本快照（供「切换回 V1/V2」）。
        """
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
                version = 1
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
            # 版本快照（幂等 INSERT，已存在则跳过——理论上同一 task+version 只会写一次）
            await self._conn.execute(
                """INSERT OR IGNORE INTO report_versions
                   (task_id, version, sections, coverage, status, researched_at,
                    volatility, freshness_status, saved_at)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (
                    report.task_id,
                    version,
                    json.dumps(report.sections),
                    json.dumps(report.coverage),
                    report.status,
                    report.researched_at,
                    report.volatility,
                    report.freshness_status,
                    now_iso(),
                ),
            )
            await self._conn.commit()

    async def get_report(self, task_id: str, version: int | None = None) -> Report | None:
        """查报告。
        - version=None：返回 reports 表最新行。
        - version=N：优先查 report_versions；不存在再看 reports.version 是否正好 == N（老数据兼容）。
        """
        if version is None:
            async with self._lock:
                cur = await self._conn.execute(
                    "SELECT * FROM reports WHERE task_id=?", (task_id,)
                )
                row = await cur.fetchone()
                if row:
                    return self._report_from_row(dict(row))
                # reports 主表缺失（历史数据迁移前没跑补齐）→ fallback 到 report_versions 最新一条
                cur = await self._conn.execute(
                    """SELECT task_id, version, sections, coverage, status,
                              researched_at, volatility, freshness_status, saved_at
                       FROM report_versions
                       WHERE task_id=? ORDER BY version DESC LIMIT 1""",
                    (task_id,),
                )
                row = await cur.fetchone()
                if not row:
                    return None
                d = dict(row)
                return Report(
                    id=None,
                    task_id=d["task_id"],
                    sections=json.loads(d["sections"]),
                    coverage=normalize_coverage_keys(json.loads(d["coverage"])),
                    status=d["status"],
                    version=d["version"],
                    researched_at=d["researched_at"],
                    volatility=d["volatility"],
                    freshness_status=d["freshness_status"],
                )

        async with self._lock:
            cur = await self._conn.execute(
                """SELECT task_id, version, sections, coverage, status,
                          researched_at, volatility, freshness_status, saved_at
                   FROM report_versions WHERE task_id=? AND version=?""",
                (task_id, version),
            )
            row = await cur.fetchone()
            if row:
                d = dict(row)
                return Report(
                    id=None,  # 版本快照没有 reports.id
                    task_id=d["task_id"],
                    sections=json.loads(d["sections"]),
                    coverage=normalize_coverage_keys(json.loads(d["coverage"])),
                    status=d["status"],
                    version=d["version"],
                    researched_at=d["researched_at"],
                    volatility=d["volatility"],
                    freshness_status=d["freshness_status"],
                )
            # 老数据兼容：reports 表当前 version 正好等于请求 version
            cur = await self._conn.execute(
                "SELECT * FROM reports WHERE task_id=? AND version=?", (task_id, version)
            )
            row = await cur.fetchone()
            return self._report_from_row(dict(row)) if row else None

    async def list_report_versions(self, task_id: str) -> list[dict]:
        """返回该任务所有历史版本（version, saved_at, status）。用于 UI 版本切换下拉。"""
        async with self._lock:
            # 先取 report_versions（有历史快照），再补 reports 当前版本占位
            cur = await self._conn.execute(
                "SELECT version, saved_at, status FROM report_versions WHERE task_id=? ORDER BY version",
                (task_id,),
            )
            rows = [dict(r) for r in await cur.fetchall()]
            if rows:
                return rows
            cur = await self._conn.execute(
                "SELECT version, researched_at AS saved_at, status FROM reports WHERE task_id=?",
                (task_id,),
            )
            row = await cur.fetchone()
            return [dict(row)] if row else []

    async def get_report_by_id(self, report_id: int) -> Report | None:
        """按 reports.id 查报告（mark-stale 按 report_id 定位用）。"""
        async with self._lock:
            cur = await self._conn.execute("SELECT * FROM reports WHERE id=?", (report_id,))
            row = await cur.fetchone()
        if not row:
            return None
        d = dict(row)
        return self._report_from_row(d)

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

    async def publish_report_version(
        self, task_id: str, version: int, report: Report
    ) -> None:
        """确认定稿时把选定版本内容写回 reports 主表并标 confirmed。

        知识库（list_confirmed_reports / get_report(version=None)）只读 reports 行，
        因此把用户选定版本（而非默认最新版本）的 sections/coverage 写回主表，
        使知识库列表/详情都展示该版本；其余版本仅保留在 report_versions 历史快照，
        不进知识库。researched_at 优先取该版本快照的研究时间。
        """
        async with self._lock:
            await self._conn.execute(
                """UPDATE reports
                   SET sections=?, coverage=?, status='confirmed',
                       version=?, researched_at=COALESCE(?, researched_at)
                   WHERE task_id=?""",
                (
                    json.dumps(report.sections),
                    json.dumps(report.coverage),
                    version,
                    report.researched_at,
                    task_id,
                ),
            )
            await self._conn.commit()

    async def ensure_researched_at(self, task_id: str, fallback: str) -> None:
        """reports.researched_at 为空 → 用 fallback 补写（兼容历史数据）。

        知识库卡片"研究于"显示依赖 researched_at；writer 在新增版本时已经写入，
        但对存量报告（升级前的数据）以及 writer 未覆盖的边界路径（reuse/verify），
        这里兜底一次，避免卡片"—"。
        """
        async with self._lock:
            await self._conn.execute(
                "UPDATE reports SET researched_at=COALESCE(researched_at, ?) WHERE task_id=?",
                (fallback, task_id),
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
                   WHERE r.status='confirmed' AND COALESCE(t.deleted,0)=0
                   ORDER BY COALESCE(r.researched_at, '') DESC, r.id DESC
                   LIMIT ?""",
                (limit,),
            )
            rows = await cur.fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["coverage"] = normalize_coverage_keys(json.loads(d.get("coverage") or "{}"))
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
