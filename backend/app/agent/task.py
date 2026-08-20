"""任务状态机（PRD §3.3 状态机的代码化）。

合法转换由 TRANSITIONS 表约束；非法转换抛 TaskStateError。
- US-11「随时中断」：除 PENDING/终态外，进行中状态均可 CANCELLED。
- US-13「反馈迭代 ≤3 轮」：round_increment 返回 limit_reached。
"""

from __future__ import annotations

from enum import Enum

from app.infra.db import Database
from app.models import Task, now_iso

MAX_ROUNDS = 3  # US-13：反馈迭代上限


class TaskStatus(str, Enum):
    """任务全生命周期状态。"""

    PENDING = "PENDING"
    INTENT = "INTENT"
    AWAITING_INPUT = "AWAITING_INPUT"
    KNOWLEDGE = "KNOWLEDGE"
    FRESHNESS = "FRESHNESS"
    PLANNED = "PLANNED"
    SEARCHING = "SEARCHING"
    JUDGING = "JUDGING"
    WRITING = "WRITING"
    REVIEW = "REVIEW"
    CONFIRMED = "CONFIRMED"
    DONE = "DONE"
    FAILED = "FAILED"
    PARTIAL = "PARTIAL"
    CANCELLED = "CANCELLED"


# 合法转换表（from → 允许的 to 集合）。终态空集表示不可再转。
TRANSITIONS: dict[TaskStatus, set[TaskStatus]] = {
    TaskStatus.PENDING: {TaskStatus.INTENT, TaskStatus.FAILED, TaskStatus.CANCELLED},
    TaskStatus.INTENT: {
        TaskStatus.AWAITING_INPUT,
        TaskStatus.KNOWLEDGE,
        TaskStatus.FAILED,
        TaskStatus.CANCELLED,
    },
    TaskStatus.AWAITING_INPUT: {TaskStatus.INTENT, TaskStatus.CANCELLED},  # 用户补充后回 INTENT
    TaskStatus.KNOWLEDGE: {  # 命中复用→WRITING；不足→PLANNED
        TaskStatus.FRESHNESS,
        TaskStatus.PLANNED,
        TaskStatus.WRITING,
        TaskStatus.FAILED,
        TaskStatus.CANCELLED,
    },
    TaskStatus.FRESHNESS: {  # REUSE→WRITING；VERIFY/REFRESH→PLANNED
        TaskStatus.PLANNED,
        TaskStatus.WRITING,
        TaskStatus.FAILED,
        TaskStatus.CANCELLED,
    },
    TaskStatus.PLANNED: {TaskStatus.SEARCHING, TaskStatus.FAILED, TaskStatus.CANCELLED},
    TaskStatus.SEARCHING: {TaskStatus.JUDGING, TaskStatus.FAILED, TaskStatus.CANCELLED},
    TaskStatus.JUDGING: {  # 覆盖不足→SEARCHING；达标→WRITING
        TaskStatus.SEARCHING,
        TaskStatus.WRITING,
        TaskStatus.FAILED,
        TaskStatus.CANCELLED,
    },
    TaskStatus.WRITING: {
        TaskStatus.REVIEW,
        TaskStatus.PARTIAL,
        TaskStatus.FAILED,
        TaskStatus.CANCELLED,
    },
    TaskStatus.REVIEW: {
        TaskStatus.CONFIRMED,
        TaskStatus.SEARCHING,
        TaskStatus.CANCELLED,
    },  # feedback→SEARCHING
    TaskStatus.CONFIRMED: {TaskStatus.DONE},
    TaskStatus.DONE: set(),
    TaskStatus.FAILED: set(),
    TaskStatus.PARTIAL: set(),
    TaskStatus.CANCELLED: set(),
}


class TaskStateError(Exception):
    """非法状态转换或任务不存在。"""


class TaskManager:
    """任务状态全生命周期管理。"""

    def __init__(self, db: Database) -> None:
        self.db = db

    async def create(
        self,
        topic: str,
        entity: str,
        category: str,
        depth: str,
        budget: int,
        max_steps: int,
    ) -> Task:
        """创建任务（PENDING）并写入预算/步数上限。

        db.create_task 不接受 budget/max_steps（M1 设计），故后接 update_task 补。
        """
        task = await self.db.create_task(topic, entity, category, depth)
        await self.db.update_task(task.id, search_budget=budget, max_steps=max_steps)
        task.search_budget = budget
        task.max_steps = max_steps
        return task

    async def transition(self, task_id: str, new_status: TaskStatus) -> Task:
        """校验合法转换；非法抛 TaskStateError；更新 updated_at。"""
        task = await self.db.get_task(task_id)
        if task is None:
            raise TaskStateError(f"task {task_id} not found")
        cur = TaskStatus(task.status)
        allowed = TRANSITIONS.get(cur, set())
        if new_status not in allowed:
            raise TaskStateError(f"非法转换: {cur.value} → {new_status.value}")
        await self.db.update_task(task_id, status=new_status.value)
        task.status = new_status.value
        task.updated_at = now_iso()
        return task

    async def get(self, task_id: str) -> Task | None:
        return await self.db.get_task(task_id)

    async def fail(self, task_id: str, error_code: str, message: str) -> Task:
        """置 FAILED 并记录 error_code（存 notes，便于追溯）。"""
        task = await self.db.get_task(task_id)
        if task is None:
            raise TaskStateError(f"task {task_id} not found")
        await self.db.update_task(task_id, status=TaskStatus.FAILED.value)
        await self.db.insert_note(task_id, f"[error:{error_code}] {message}")
        task.status = TaskStatus.FAILED.value
        return task

    async def round_increment(self, task_id: str) -> tuple[int, bool]:
        """反馈轮次 +1（REVIEW→SEARCHING 时调用）。达到 MAX_ROUNDS 返回 limit_reached=True。

        返回 (new_round, limit_reached)。已达上限时不再递增。
        """
        task = await self.db.get_task(task_id)
        if task is None:
            raise TaskStateError(f"task {task_id} not found")
        cur_round = task.current_round
        new_round = min(cur_round + 1, MAX_ROUNDS)
        limit_reached = new_round >= MAX_ROUNDS
        if new_round != cur_round:
            await self.db.update_task(task_id, current_round=new_round)
        return new_round, limit_reached
