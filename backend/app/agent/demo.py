"""CLI 冒烟：mock 模式跑通完整研究流程，生成 6 节报告。

运行：
    python -m app.agent.demo --topic "帮我研究 Coze" --mock
    python -m app.agent.demo --topic Coze --mock --depth deep --auto-confirm

事件流向 stderr/日志，报告内容流向 stdout。
"""

from __future__ import annotations

import argparse
import asyncio
import os
import tempfile

from app.agent.executor import PrintEventSink, run_task
from app.agent.task import TaskManager
from app.infra.config import get_settings, reset_settings_cache
from app.infra.db import Database
from app.infra.logger import log_event, setup_logger


async def main() -> None:
    parser = argparse.ArgumentParser(description="竞品研究 Agent CLI 冒烟")
    parser.add_argument("--topic", required=True, help="研究主题（如「帮我研究 Coze」）")
    parser.add_argument("--mock", action="store_true", help="强制 mock 模式（不触网/无 Key）")
    parser.add_argument(
        "--depth", default="standard", choices=["light", "standard", "deep"], help="研究深度"
    )
    parser.add_argument(
        "--auto-confirm",
        action="store_true",
        help="自动确认报告并入库知识库（演示完整 DONE 生命周期）",
    )
    parser.add_argument(
        "--budget",
        type=int,
        default=None,
        help="搜索次数上限（默认 settings.MAX_SEARCH_BUDGET）",
    )
    parser.add_argument(
        "--max-steps", type=int, default=None, help="推理步数上限（默认 settings.MAX_STEPS）"
    )
    args = parser.parse_args()

    if args.mock:
        os.environ["MOCK_MODE"] = "true"
    reset_settings_cache()
    s = get_settings()
    setup_logger(s.LOG_LEVEL, s.LOG_DIR)
    log_event("demo", "start", topic=args.topic, mock=args.mock, depth=args.depth)

    # 临时 db（演示隔离，不污染真实知识库）
    db = Database(os.path.join(tempfile.mkdtemp(prefix="agent_demo_"), "demo.db"))
    await db.init()
    tm = TaskManager(db)
    t = await tm.create(
        args.topic,
        entity=None,
        category=None,
        depth=args.depth,
        budget=args.budget if args.budget is not None else s.MAX_SEARCH_BUDGET,
        max_steps=args.max_steps if args.max_steps is not None else s.MAX_STEPS,
    )
    print("=" * 60)
    print(f"[demo] task_id={t.id[:8]} topic={args.topic!r} mock={s.is_mock()}")
    print("=" * 60)

    try:
        await run_task(t.id, PrintEventSink(), db=db, search=None, auto_confirm=args.auto_confirm)
    except Exception as e:  # noqa: BLE001 - demo 顶层吞错以打印结果
        print(f"[demo] run_task 异常: {type(e).__name__}: {e}")

    await _print_report(db, t.id)
    final = await tm.get(t.id)
    print(f"[demo] final status={final.status}")
    await db.close()
    log_event("demo", "done", status="ok")


async def _print_report(db: Database, task_id: str) -> None:
    report = await db.get_report(task_id)
    print("=" * 60)
    if report is None:
        print("[demo] 未生成报告（任务可能停在 AWAITING_INPUT 或 FAILED）")
        return
    print(f"报告  version={report.version} status={report.status} coverage={report.coverage}")
    print("=" * 60)
    for i, sec in enumerate(report.sections, 1):
        if not isinstance(sec, dict):
            continue
        title = sec.get("title", f"节{i}")
        content = sec.get("content", "")
        cites = sec.get("citations", [])
        print(f"\n## {i}. {title}")
        print(content[:400] if len(content) > 400 else content)
        if cites:
            print(f"引用: {', '.join(cites[:3])}")


if __name__ == "__main__":
    asyncio.run(main())
