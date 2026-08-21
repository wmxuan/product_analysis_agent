"""数据库测试：建表、六表 CRUD、UNIQUE 冲突、余弦排序、版本递增。

全部用临时 SQLite 文件，mock 模式无关（db 不触外部依赖）。
"""

from __future__ import annotations

import asyncio

import aiosqlite
import pytest
from app.models import Chunk, Report

pytestmark = pytest.mark.asyncio


async def _table_exists(conn: aiosqlite.Connection, name: str) -> bool:
    cur = await conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    )
    return await cur.fetchone() is not None


async def test_init_creates_six_tables(db):
    """建表后六张表均存在。"""
    for t in ("tasks", "sources", "chunks", "notes", "reports", "feedbacks"):
        assert await _table_exists(db._conn, t), f"表 {t} 未创建"


async def test_wal_mode(db):
    """WAL 模式已开启。"""
    async with db._lock:
        cur = await db._conn.execute("PRAGMA journal_mode")
        row = await cur.fetchone()
    assert row[0].lower() == "wal"


async def test_task_crud(db):
    """tasks 表 create/get/update/list。"""
    t = await db.create_task(topic="Coze", entity="Coze", category="AI 平台", depth="standard")
    assert t.id
    assert t.status == "PENDING"
    assert t.depth == "standard"

    got = await db.get_task(t.id)
    assert got is not None
    assert got.topic == "Coze"
    assert got.entity == "Coze"

    await db.update_task(t.id, status="RUNNING", search_budget=8, current_round=2)
    updated = await db.get_task(t.id)
    assert updated.status == "RUNNING"
    assert updated.search_budget == 8
    assert updated.current_round == 2

    # list 倒序
    t2 = await db.create_task(topic="Dify", entity="Dify", category=None, depth="light")
    tasks = await db.list_tasks(limit=10)
    assert len(tasks) == 2
    assert tasks[0].id == t2.id  # 最新的在前


async def test_get_task_missing_returns_none(db):
    """不存在的 task 返回 None 不抛错。"""
    assert await db.get_task("nonexistent-id") is None


async def test_source_insert_and_unique(db):
    """sources 表 UNIQUE URL 冲突返回 None。"""
    t = await db.create_task(topic="Coze", entity=None, category=None)
    src1 = await db.insert_source(t.id, "https://example.com/a", "A")
    assert src1 is not None
    assert src1.id is not None

    # 重复 URL → None
    src2 = await db.insert_source(t.id, "https://example.com/a", "A again")
    assert src2 is None

    srcs = await db.get_sources(t.id)
    assert len(srcs) == 1
    assert srcs[0].url == "https://example.com/a"


async def test_has_url(db):
    """has_url 防重复抓。"""
    t = await db.create_task(topic="X", entity=None, category=None)
    assert await db.has_url(t.id, "https://a.com") is False
    await db.insert_source(t.id, "https://a.com", "A")
    assert await db.has_url(t.id, "https://a.com") is True
    # 不同任务不共享
    t2 = await db.create_task(topic="Y", entity=None, category=None)
    assert await db.has_url(t2.id, "https://a.com") is False


async def test_chunks_insert_and_empty_skipped(db):
    """embedding 空列表跳过；返回实际插入数。"""
    t = await db.create_task(topic="X", entity=None, category=None)
    src = await db.insert_source(t.id, "https://a.com", "A")
    c1 = Chunk(
        task_id=t.id, source_id=src.id, content="hello", embedding=[0.1, 0.2], source_url=src.url
    )
    c2 = Chunk(task_id=t.id, source_id=src.id, content="empty", embedding=[], source_url=src.url)
    n = await db.insert_chunks([c1, c2])
    assert n == 1  # 空向量跳过

    # chunk_count 回填
    srcs = await db.get_sources(t.id)
    assert srcs[0].chunk_count == 1


async def test_search_chunks_cosine_ranking(db):
    """余弦排序：查询向量与某 chunk 相同 → top1 命中且相似度 1.0。"""
    t = await db.create_task(topic="X", entity=None, category=None)
    src = await db.insert_source(t.id, "https://a.com", "A")
    vec_a = [1.0, 0.0, 0.0]
    vec_b = [0.0, 1.0, 0.0]
    vec_c = [0.7, 0.7, 0.0]  # 与 a 余弦=0.7，与 b 余弦=0.7
    chunks = [
        Chunk(task_id=t.id, source_id=src.id, content="A", embedding=vec_a, source_url=src.url),
        Chunk(task_id=t.id, source_id=src.id, content="B", embedding=vec_b, source_url=src.url),
        Chunk(task_id=t.id, source_id=src.id, content="C", embedding=vec_c, source_url=src.url),
    ]
    await db.insert_chunks(chunks)

    # 查询向量 = vec_a → A 完全匹配排第一
    found = await db.search_chunks(t.id, query_vec=vec_a, limit=3)
    assert len(found) == 3
    assert found[0].content == "A"
    assert found[0].embedding == vec_a

    # 不传 query_vec → 返回全部（不排序）
    all_chunks = await db.search_chunks(t.id, limit=10)
    assert len(all_chunks) == 3


async def test_search_knowledge_cross_task(db):
    """跨任务检索已确认块：未确认不返回，确认后返回且排除当前任务。"""
    t1 = await db.create_task(topic="A", entity=None, category=None)
    t2 = await db.create_task(topic="B", entity=None, category=None)
    s1 = await db.insert_source(t1.id, "https://a.com", "A")
    s2 = await db.insert_source(t2.id, "https://b.com", "B")
    await db.insert_chunks(
        [
            Chunk(
                task_id=t1.id,
                source_id=s1.id,
                content="KB-A",
                embedding=[1.0, 0.0],
                source_url=s1.url,
            ),
        ]
    )
    await db.insert_chunks(
        [
            Chunk(
                task_id=t2.id,
                source_id=s2.id,
                content="KB-B",
                embedding=[0.9, 0.1],
                source_url=s2.url,
            ),
        ]
    )

    # 未确认 → 知识库为空
    res = await db.search_knowledge([1.0, 0.0], top_k=5)
    assert res == []

    # 确认 t1
    n = await db.mark_confirmed(t1.id)
    assert n == 1

    # 排除当前任务 t1 → 只剩空
    res = await db.search_knowledge([1.0, 0.0], top_k=5, exclude_task=t1.id)
    assert res == []

    # 不排除 → 命中 t1 的块
    res = await db.search_knowledge([1.0, 0.0], top_k=5)
    assert len(res) == 1
    assert res[0].content == "KB-A"


async def test_notes(db):
    """notes 表 CRUD。"""
    t = await db.create_task(topic="X", entity=None, category=None)
    await db.insert_note(t.id, "note 1")
    await db.insert_note(t.id, "note 2")
    notes = await db.get_notes(t.id)
    assert len(notes) == 2
    assert notes[0].content == "note 1"


async def test_report_upsert_version_increment(db):
    """upsert_report 版本递增。"""
    t = await db.create_task(topic="X", entity=None, category=None)
    r1 = Report(
        task_id=t.id,
        sections=[{"section": "1", "content": "v1"}],
        coverage={"1": 100},
    )
    await db.upsert_report(r1)
    got = await db.get_report(t.id)
    assert got is not None
    assert got.version == 1
    # coverage 数字键被 normalize_coverage_keys 归一化为语义键（1→background）
    assert got.coverage == {"background": 100}

    # 再次 upsert → version 2
    r2 = Report(
        task_id=t.id,
        sections=[{"section": "1", "content": "v2"}],
        coverage={"1": 50, "2": 50},
    )
    await db.upsert_report(r2)
    got = await db.get_report(t.id)
    assert got.version == 2
    assert got.coverage == {"background": 50, "solution": 50}

    # 请求旧版本（V2 后新增 report_versions 快照表）→ 可查
    v1 = await db.get_report(t.id, version=1)
    assert v1 is not None
    assert v1.version == 1
    assert v1.sections == [{"section": "1", "content": "v1"}]
    assert v1.coverage == {"background": 100}
    # 请求当前版本 → 返回
    assert await db.get_report(t.id, version=2) is not None
    # 不存在版本 → None
    assert await db.get_report(t.id, version=7) is None
    # list_report_versions：2 个版本，按版本正序（dict 形式：version/saved_at/status）
    vs = await db.list_report_versions(t.id)
    assert [v["version"] for v in vs] == [1, 2]


async def test_publish_report_version_promotes_selected_version(db):
    """确认定稿指定版本：把该版本内容写回 reports 主表并标 confirmed。

    知识库只读 reports 主表，因此选定 v1 入库后，get_report(主表) 返回 v1 内容，
    而 v2 内容仅留在 report_versions 历史快照（不进知识库）。
    """
    t = await db.create_task(topic="X", entity=None, category=None)
    # v1 内容
    await db.upsert_report(
        Report(task_id=t.id, sections=[{"section": "1", "content": "V1 文档"}], coverage={"1": 100})
    )
    # v2 内容（最新，upsert 递增到 version=2）
    await db.upsert_report(
        Report(task_id=t.id, sections=[{"section": "1", "content": "V2 文档"}], coverage={"1": 100})
    )
    # 此时主表 = 最新 v2
    latest = await db.get_report(t.id)
    assert latest.version == 2
    assert latest.sections == [{"section": "1", "content": "V2 文档"}]
    assert latest.status == "draft"

    # 取 v1 快照，确认定稿 v1（而非最新 v2）
    v1 = await db.get_report(t.id, version=1)
    assert v1 is not None
    await db.publish_report_version(t.id, 1, v1)

    # 主表现在 = v1 内容 + confirmed + version=1
    pub = await db.get_report(t.id)
    assert pub.version == 1
    assert pub.sections == [{"section": "1", "content": "V1 文档"}]
    assert pub.status == "confirmed"

    # 历史快照仍在（v1/v2 都可查），但知识库只读主表 → 只展示 v1
    v2 = await db.get_report(t.id, version=2)
    assert v2 is not None
    assert v2.sections == [{"section": "1", "content": "V2 文档"}]
    # 知识库列表只读主表，命中且 coverage 为 v1（已归一化，键 1→background）
    reps = await db.list_confirmed_reports()
    hit = next((r for r in reps if r["task_id"] == t.id), None)
    assert hit is not None
    assert hit["coverage"] == {"background": 100}


async def test_report_missing_returns_none(db):
    assert await db.get_report("no-such-task") is None


async def test_update_freshness(db):
    """update_freshness 更新报告新鲜度状态。"""
    t = await db.create_task(topic="X", entity=None, category=None)
    await db.upsert_report(Report(task_id=t.id, sections=[], coverage={}))
    await db.update_freshness(t.id, "stale")
    got = await db.get_report(t.id)
    assert got.freshness_status == "stale"


async def test_feedbacks(db):
    """feedbacks 表 CRUD。"""
    t = await db.create_task(topic="X", entity=None, category=None)
    await db.insert_feedback(t.id, "太简略", round=1)
    await db.insert_feedback(t.id, "补充定价", round=2)
    fbs = await db.get_feedbacks(t.id)
    assert len(fbs) == 2
    assert fbs[0].message == "太简略"
    assert fbs[1].round == 2


async def test_mark_confirmed_returns_count(db):
    """mark_confirmed 返回更新行数。"""
    t = await db.create_task(topic="X", entity=None, category=None)
    src = await db.insert_source(t.id, "https://a.com", "A")
    await db.insert_chunks(
        [
            Chunk(task_id=t.id, source_id=src.id, content="A", embedding=[1.0], source_url=src.url),
            Chunk(task_id=t.id, source_id=src.id, content="B", embedding=[2.0], source_url=src.url),
        ]
    )
    n = await db.mark_confirmed(t.id)
    assert n == 2


async def test_concurrent_access_safe(db):
    """单连接 + 锁下并发读写不报错（基本冒烟）。"""
    t = await db.create_task(topic="X", entity=None, category=None)

    async def write(i):
        await db.insert_note(t.id, f"note {i}")

    await asyncio.gather(*[write(i) for i in range(5)])
    notes = await db.get_notes(t.id)
    assert len(notes) == 5


async def test_count_chunks(db):
    """count_chunks 返回任务块数（空任务/已入库任务）。"""
    t = await db.create_task(topic="X", entity=None, category=None)
    assert await db.count_chunks(t.id) == 0  # 空
    src = await db.insert_source(t.id, "https://a.com", "A")
    await db.insert_chunks(
        [
            Chunk(task_id=t.id, source_id=src.id, content="A", embedding=[1.0], source_url=src.url),
            Chunk(task_id=t.id, source_id=src.id, content="B", embedding=[2.0], source_url=src.url),
            Chunk(task_id=t.id, source_id=src.id, content="C", embedding=[3.0], source_url=src.url),
        ]
    )
    assert await db.count_chunks(t.id) == 3
