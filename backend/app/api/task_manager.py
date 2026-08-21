"""异步任务编排（PRD §3.2 控制台后端）。

- 主研究任务占并发槽（MAX_CONCURRENCY）；feedback/confirm 轻量不占槽。
- cancel 协作式：设 CANCELLED 状态，executor 每步检查退出（M3 executor 已支持）。
- on_startup：服务重启恢复——进行中状态标 FAILED(interrupted)，REVIEW 保留。

命名说明：本模块的 TaskManager 是 API 编排器（提交/取消后台任务）；
app.agent.task.TaskManager 是状态机，这里别名为 AgentTaskManager 避免混淆。
"""

from __future__ import annotations

import asyncio
from typing import Literal

from loguru import logger

from app.agent.executor import apply_feedback, confirm_task, run_task
from app.agent.task import TaskManager as AgentTaskManager
from app.agent.task import TaskStatus
from app.api.sse import SSESink, TaskBroker
from app.infra.db import Database

# 进行中状态：重启时需标 interrupted（防僵尸「运行中」）
_IN_PROGRESS = {
    TaskStatus.PENDING.value,
    TaskStatus.INTENT.value,
    TaskStatus.KNOWLEDGE.value,
    TaskStatus.FRESHNESS.value,
    TaskStatus.PLANNED.value,
    TaskStatus.SEARCHING.value,
    TaskStatus.JUDGING.value,
    TaskStatus.WRITING.value,
}


class TaskManager:
    """后台任务生命周期编排器。

    submit_research 占并发槽；submit_incremental 不占（feedback/confirm 轻量）。
    """

    def __init__(self, broker: TaskBroker, semaphore: asyncio.Semaphore, db: Database) -> None:
        self.broker = broker
        self._semaphore = semaphore
        self._db = db
        self._tasks: dict[str, asyncio.Task] = {}

    async def submit_research(self, task_id: str) -> None:
        """主研究任务：acquire(semaphore) → executor.run_task(SSESink)。fire-and-forget。"""

        async def _run() -> None:
            try:
                async with self._semaphore:
                    sink = SSESink(task_id, self.broker, db=self._db)
                    await run_task(task_id, sink, db=self._db)
            except Exception:  # noqa: BLE001 - run_task 已 tm.fail+emit，这里仅记日志
                logger.exception(f"research task {task_id} 后台执行异常")

        self._track(task_id, asyncio.create_task(_run()))

    async def submit_incremental(
        self,
        task_id: str,
        kind: Literal["feedback", "confirm"],
        message: str | None = None,
        version: int | None = None,
    ) -> None:
        """轻量任务（不占并发槽）。

        feedback → executor.apply_feedback；confirm → executor.confirm_task
        （version 指定要定稿入库的版本，None 取最新）。fire-and-forget；状态校验由路由层先做。
        """

        async def _run() -> None:
            try:
                sink = SSESink(task_id, self.broker, db=self._db)
                if kind == "feedback":
                    await apply_feedback(task_id, message, sink, db=self._db)
                elif kind == "confirm":
                    await confirm_task(task_id, sink, db=self._db, version=version)
            except Exception:  # noqa: BLE001 - 子函数已 tm.fail+emit
                logger.exception(f"incremental task {task_id} ({kind}) 后台执行异常")

        self._track(task_id, asyncio.create_task(_run()))

    async def submit_cancel(self, task_id: str) -> None:
        """协作式取消：REVIEW/进行中 → CANCELLED。executor 下次检查即退出。

        路由层已校验非终态；本方法直接置 CANCELLED 并广播事件（覆盖无运行 executor 的场景）。
        """
        tm = AgentTaskManager(self._db)
        await tm.transition(task_id, TaskStatus.CANCELLED)
        await self.broker.publish(task_id, {"type": "status", "state": "CANCELLED"})

    async def force_stop(self, task_id: str) -> bool:
        """强制停止后台任务（删除任务时用）：cancel asyncio task 并移出跟踪表。

        与 submit_cancel（协作式）不同，直接撤销后台协程，不等 executor 自行退出。
        返回是否曾存在运行中的后台任务（False = 本就没在跑）。
        """
        t = self._tasks.pop(task_id, None)
        if t is None:
            return False
        if not t.done():
            t.cancel()
            try:
                await t
            except asyncio.CancelledError:
                pass
            except Exception:  # noqa: BLE001 - 删除路径，吞掉 executor 残留异常
                pass
        return True

    def active_count(self) -> int:
        """当前未完成的后台任务数（调试/状态用）。"""
        return sum(1 for t in self._tasks.values() if not t.done())

    async def on_startup(self) -> None:
        """服务重启恢复：进行中状态标 FAILED(interrupted)；REVIEW 保留；终态不动。

        M6 可升级为断点续跑；本 M 诚实标记即可。
        """
        tm = AgentTaskManager(self._db)
        marked = 0
        for t in await self._db.list_tasks(limit=100000):
            if t.status in _IN_PROGRESS:
                await tm.fail(t.id, "interrupted", "服务重启时标记为中断（进行中状态）")
                marked += 1
        if marked:
            logger.info(f"on_startup: {marked} 个进行中任务标记为 interrupted")

    def _track(self, task_id: str, aio_task: asyncio.Task) -> None:
        """登记后台任务，完成后自动清理。同任务新提交会取消旧的。"""
        old = self._tasks.get(task_id)
        if old is not None and not old.done():
            old.cancel()
        self._tasks[task_id] = aio_task
        aio_task.add_done_callback(lambda _: self._tasks.pop(task_id, None))
