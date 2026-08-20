"""infra 冒烟脚本（mock 全链）。

运行：python -m app.infra.smoke
强制 MOCK_MODE=true，跑通 config→logger→db→search→fetch→embedding→db 写入→向量检索→llm 全链。
"""

from __future__ import annotations

import asyncio
import os
import tempfile

from pydantic import BaseModel

from app.models import Chunk, Report

from .config import get_settings, reset_settings_cache
from .db import Database
from .embedding import get_embedding
from .fetch import fetch
from .llm import get_llm
from .logger import log_event, setup_logger
from .search import get_search_adapter


class IntentSchema(BaseModel):
    """演示 complete_json 的目标 schema（字段均带默认值，mock 可构造合法实例）。"""

    entity: str = ""
    category: str = ""
    depth: str = "standard"


async def main() -> None:
    # 强制 mock 全链
    os.environ["MOCK_MODE"] = "true"
    reset_settings_cache()
    s = get_settings()

    setup_logger(s.LOG_LEVEL, s.LOG_DIR)
    log_event("smoke", "smoke_start")

    print("=" * 60)
    print("infra 冒烟（mock 模式）")
    print("=" * 60)
    print(f"[config] is_mock={s.is_mock()}  EMBEDDING_DIM={s.EMBEDDING_DIM}")

    # 1. 数据库
    db_path = os.path.join(tempfile.mkdtemp(prefix="agent_smoke_"), "smoke.db")
    db = Database(db_path)
    await db.init()
    task = await db.create_task(topic="Coze", entity="Coze", category="AI 平台", depth="standard")
    print(f"[db] 建表+建任务 OK: task_id={task.id[:8]}  status={task.status}")

    # 2. 搜索
    adapter = get_search_adapter(s)
    results = await adapter.search("Coze AI 平台")
    print(f"[search] mock 返回 {len(results)} 条，首条: {results[0].title}")

    # 3. 抓取
    text = await fetch(results[0].url)
    print(f"[fetch] mock 正文 {len(text)} 字符")

    # 4. embedding
    emb = get_embedding(s)
    vecs = await emb.embed([text])
    print(f"[embedding] 向量维度={len(vecs[0])} 期望={s.EMBEDDING_DIM}")

    # 5. 入库
    src = await db.insert_source(task.id, results[0].url, results[0].title)
    chunk = Chunk(
        task_id=task.id,
        source_id=src.id,
        content=text,
        embedding=vecs[0],
        source_url=results[0].url,
    )
    n = await db.insert_chunks([chunk])
    print(f"[db] 插入 source + {n} 个 chunk")

    # 6. 向量检索（动态库）
    found = await db.search_chunks(task.id, query_vec=vecs[0], limit=3)
    print(f"[db] search_chunks 命中 {len(found)} 条，top1 相似度同源（应为自身）")

    # 7. LLM（mock）
    llm = get_llm(s)
    intent = await llm.complete_json("研究 Coze", IntentSchema, system="你是意图识别")
    usage = llm.get_usage_summary()
    print(f"[llm] complete_json 返回 IntentSchema(entity={intent.entity!r})")
    print(f"[llm] usage: calls={usage['calls']} cost≈{usage['cost']:.6f} 元")

    # 8. 报告
    await db.upsert_report(
        Report(
            task_id=task.id,
            sections=[{"section": "1 背景与问题", "content": "Coze 是 AI 应用开发平台"}],
            coverage={"1": 100, "2": 0, "3": 0, "4": 0, "5": 0, "6": 0},
        )
    )
    rep = await db.get_report(task.id)
    print(f"[db] upsert_report+get_report OK: version={rep.version} coverage={rep.coverage}")

    await db.close()
    log_event("smoke", "smoke_done", status="ok")
    print("=" * 60)
    print("✅ infra mock 全链冒烟通过")
    print("=" * 60)


if __name__ == "__main__":
    asyncio.run(main())
