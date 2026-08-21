"""SSE 事件广播（PRD §3.2 实时进度流 + §5.2 事件协议）。

- TaskBroker：按 task_id 隔离的事件中心。多订阅者、断连清理、刷新回放、心跳。
- SSESink：实现 executor.EventSink，把 executor 事件 publish 到 broker。
- sse_endpoint：FastAPI 路由，把 broker 队列转成 text/event-stream。

关键防坑：
- 发布方不被慢消费者阻塞（订阅队列满 → 丢最旧）。
- 心跳防代理超时断连（每 SSE_HEARTBEAT 秒 yield ": ping"）。
- 断连（CancelledError/disconnect）→ finally unsubscribe 清理。
"""

from __future__ import annotations

import asyncio
import json
from collections import deque
from typing import TYPE_CHECKING

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from app.infra.config import get_settings

if TYPE_CHECKING:
    from app.infra.db import Database

router = APIRouter(prefix="/api/v1", tags=["sse"])

_HISTORY_MAXLEN = 200  # 每任务事件历史 buffer 上限（供新连接回放）
_QUEUE_MAXSIZE = 200  # 每订阅者队列上限（满则丢最旧，防阻塞发布方）


class TaskBroker:
    """按 task_id 隔离的事件中心。

    - _subscribers: {task_id: set[asyncio.Queue]}——一任务多订阅者（刷新/多设备）
    - _history: {task_id: deque(maxlen=200)}——事件历史（服务生命周期内回放）

    新增：DB 历史回填
      * publish 时若传入 db，则顺便持久化（SSESink 注入 db 实现）；
      * subscribe 时若 _history[task_id] 为空，则调用 db.list_events 从数据库回填
        最近 200 条到内存，保证"刷新页面/重启进程"后仍能看到完整进度流。
    """

    def __init__(self) -> None:
        self._subscribers: dict[str, set[asyncio.Queue]] = {}
        self._history: dict[str, deque] = {}

    async def subscribe(
        self,
        task_id: str,
        db: Database | None = None,
        limit: int = _HISTORY_MAXLEN,
        *,
        replay: bool = True,
    ) -> asyncio.Queue:
        """注册订阅者：先回放到队列（可选），再收实时事件。

        Args:
            replay: 是否回放历史事件。
              - True（默认）：新连接先把内存 / DB 里已发生过的事件塞进队列，
                保证"中途订阅/刷新页面"能看到完整进度流。
              - False：跳过回放，只收订阅之后的增量实时事件。
                用于**前端已经先拉过 /event_history JSON 回填过 store.events** 的场景，
                避免"JSON 一遍 + SSE 重放一遍" → 进度流重复两遍。

        回放来源优先级：
          1) 内存历史 _history（进程运行时实时累计最快）；
          2) 若 _history 为空且提供了 db：从 task_events 表持久化历史回填到内存，
             避免"重启后端后进度流全空"。
        """
        queue: asyncio.Queue = asyncio.Queue(maxsize=_QUEUE_MAXSIZE)
        self._subscribers.setdefault(task_id, set()).add(queue)

        if db is not None and not self._history.get(task_id):
            persisted = await db.list_events(task_id, limit=limit)
            if persisted:
                buf = deque(maxlen=_HISTORY_MAXLEN)
                buf.extend(persisted)
                self._history[task_id] = buf

        if replay:
            for event in self._history.get(task_id, []):
                try:
                    queue.put_nowait(event)
                except asyncio.QueueFull:
                    break  # 回放填满则停止（新连接拿不到更旧的历史）
        return queue

    def unsubscribe(self, task_id: str, queue: asyncio.Queue) -> None:
        """断连清理：从订阅集合移除该队列。"""
        subs = self._subscribers.get(task_id)
        if subs is not None:
            subs.discard(queue)
            if not subs:
                self._subscribers.pop(task_id, None)

    async def publish(self, task_id: str, event: dict, db: Database | None = None) -> None:
        """广播到该任务所有订阅者队列 + 写入历史 buffer；可选写入 DB 持久化。

        队列满（消费者慢）→ 丢最旧再入队，绝不阻塞发布方。
        """
        if db is not None:
            # DB 写入与订阅广播并行：不阻塞实时推送（publish 返回时可能还没落盘）
            asyncio.create_task(db.insert_event(task_id, event))
        self._history.setdefault(task_id, deque(maxlen=_HISTORY_MAXLEN)).append(event)
        for queue in list(self._subscribers.get(task_id, set())):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                try:
                    queue.get_nowait()  # 丢最旧
                except asyncio.QueueEmpty:
                    pass
                try:
                    queue.put_nowait(event)
                except asyncio.QueueFull:
                    pass  # 极端情况放弃该订阅者这条事件

    def history(self, task_id: str) -> list[dict]:
        """返回某任务历史事件（调试/测试用）。"""
        return list(self._history.get(task_id, deque()))


class SSESink:
    """实现 executor.EventSink：事件 → broker.publish；携带 db 引用持久化。"""

    def __init__(self, task_id: str, broker: TaskBroker, db: Database | None = None) -> None:
        self.task_id = task_id
        self.broker = broker
        self.db = db

    async def emit(self, task_id: str, event: dict) -> None:
        await self.broker.publish(task_id, event, db=self.db)


async def _get_db(request: Request) -> Database:
    return request.app.state.db


async def event_stream(
    queue: asyncio.Queue,
    heartbeat: float,
    broker: TaskBroker,
    task_id: str,
):
    """SSE 事件流生成器（从 sse_endpoint 抽出，便于单测）。

    - data: {json}\\n\\n：逐事件
    - : ping\\n\\n：心跳（无事件时每 heartbeat 秒）
    - finally：断连清理订阅（ASGI 服务器取消任务 → CancelledError → 兜底）
    """
    try:
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=heartbeat)
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
            except asyncio.TimeoutError:
                yield ": ping\n\n"
    finally:
        broker.unsubscribe(task_id, queue)


@router.get("/tasks/{task_id}/events")
async def sse_endpoint(
    task_id: str,
    request: Request,
    replay: bool = True,
) -> StreamingResponse:
    """SSE 端点：任务事件实时推送。

    1. 查 db 任务存在？否 → 404
    2. broker.subscribe → 按 `replay` 参数决定是否先从 DB 回填历史回放 + 接收实时事件
    3. text/event-stream：data: {json}\\n\\n
    4. 心跳：每 SSE_HEARTBEAT 秒 yield ": ping"
    5. 断连（CancelledError / 客户端关闭）→ finally unsubscribe 清理

    Query:
      replay: bool = True
        - True（默认）：新连接先把过去已经发生的历史事件推送一遍，再等增量。
          适合"刷新页面但没走 /event_history 接口"、或者"第三方直接连 SSE 看进度"的场景。
        - False：只收订阅之后产生的新事件，不回放历史。
          由前端 loadTask 流程使用：store 已经先通过 `GET /tasks/{id}/event_history`
          把历史事件 JSON 拉完放到 store.events 了，SSE 只负责后面的增量，避免显示两遍。

    注：不轮询 request.is_disconnected()（ASGITransport 下其 receive 会阻塞）；
    断连由 ASGI 服务器取消任务 → CancelledError → finally 兜底清理。
    """
    db = request.app.state.db
    if await db.get_task(task_id) is None:
        raise HTTPException(status_code=404, detail="task not found")

    broker: TaskBroker = request.app.state.broker
    heartbeat = get_settings().SSE_HEARTBEAT
    queue = await broker.subscribe(task_id, db=db, replay=replay)

    return StreamingResponse(
        event_stream(queue, heartbeat, broker, task_id),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",  # 关闭 nginx 缓冲，保证实时
            "Connection": "keep-alive",
        },
    )
