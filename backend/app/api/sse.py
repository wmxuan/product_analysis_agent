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

    _subscribers: {task_id: set[asyncio.Queue]}——一任务多订阅者（刷新/多设备）
    _history: {task_id: deque(maxlen=200)}——事件历史（服务生命周期内回放）
    """

    def __init__(self) -> None:
        self._subscribers: dict[str, set[asyncio.Queue]] = {}
        self._history: dict[str, deque] = {}

    async def subscribe(self, task_id: str) -> asyncio.Queue:
        """注册订阅者：先回放历史 buffer 到队列，再收实时事件。"""
        queue: asyncio.Queue = asyncio.Queue(maxsize=_QUEUE_MAXSIZE)
        self._subscribers.setdefault(task_id, set()).add(queue)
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

    async def publish(self, task_id: str, event: dict) -> None:
        """广播到该任务所有订阅者队列 + 写入历史 buffer。

        队列满（消费者慢）→ 丢最旧再入队，绝不阻塞发布方。
        """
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
    """实现 executor.EventSink：事件 → broker.publish。"""

    def __init__(self, task_id: str, broker: TaskBroker) -> None:
        self.task_id = task_id
        self.broker = broker

    async def emit(self, task_id: str, event: dict) -> None:
        await self.broker.publish(task_id, event)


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
async def sse_endpoint(task_id: str, request: Request) -> StreamingResponse:
    """SSE 端点：任务事件实时推送。

    1. 查 db 任务存在？否 → 404
    2. broker.subscribe → 回放历史 + 实时
    3. text/event-stream：data: {json}\\n\\n
    4. 心跳：每 SSE_HEARTBEAT 秒 yield ": ping"
    5. 断连（CancelledError / 客户端关闭）→ finally unsubscribe 清理

    注：不轮询 request.is_disconnected()（ASGITransport 下其 receive 会阻塞）；
    断连由 ASGI 服务器取消任务 → CancelledError → finally 兜底清理。
    """
    db = request.app.state.db
    if await db.get_task(task_id) is None:
        raise HTTPException(status_code=404, detail="task not found")

    broker: TaskBroker = request.app.state.broker
    heartbeat = get_settings().SSE_HEARTBEAT
    queue = await broker.subscribe(task_id)

    return StreamingResponse(
        event_stream(queue, heartbeat, broker, task_id),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",  # 关闭 nginx 缓冲，保证实时
            "Connection": "keep-alive",
        },
    )
