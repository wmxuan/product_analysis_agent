"""SSE 测试：broker 多订阅者/回放/慢消费者不阻塞 + event_stream 事件/心跳/断连清理 + 端点。

注：httpx ASGITransport 会把响应体完整 drain 后才返回，而 SSE 的 event_stream
是无限 while True 生成器 → 经 ASGITransport 调用流式端点会永久阻塞。
因此流式行为直接测 event_stream 生成器（不经 HTTP）；端点只测 404 与响应构造。
"""

from __future__ import annotations

import asyncio
import json

import pytest
from app.api.sse import SSESink, TaskBroker, event_stream, sse_endpoint

pytestmark = pytest.mark.asyncio


# ===== TaskBroker 单元测试 =====
async def test_two_subscribers_receive_same_event():
    """两个订阅者同时收同一任务事件。"""
    broker = TaskBroker()
    q1 = await broker.subscribe("t1")
    q2 = await broker.subscribe("t1")
    await broker.publish("t1", {"type": "status", "state": "INTENT"})
    assert (await q1.get()).get("state") == "INTENT"
    assert (await q2.get()).get("state") == "INTENT"


async def test_replay_history_on_new_connection():
    """刷新后新连接回放历史（≥最近事件）。"""
    broker = TaskBroker()
    await broker.publish("t1", {"type": "status", "state": "INTENT"})
    await broker.publish("t1", {"type": "plan", "keywords": ["x"]})
    assert len(broker.history("t1")) == 2

    # 新连接订阅 → 回放历史
    q = await broker.subscribe("t1")
    e1 = await q.get()
    e2 = await q.get()
    assert e1["state"] == "INTENT"
    assert e2["type"] == "plan"


async def test_slow_consumer_does_not_block_publisher():
    """慢消费者（队列满）不阻塞发布方；丢最旧。"""
    broker = TaskBroker()
    q = await broker.subscribe("t1")
    # 队列上限 200；发布 210 条应立即返回不阻塞
    loop = asyncio.get_event_loop()
    t0 = loop.time()
    for i in range(210):
        await broker.publish("t1", {"type": "tick", "i": i})
    elapsed = loop.time() - t0
    assert elapsed < 1.0  # 未阻塞

    # 最旧的被丢弃，队列仍 ≤200
    assert q.qsize() <= 200
    first = await q.get()
    # 第 0 条应已被丢（队列曾满），first.i > 0
    assert first["i"] >= 10


async def test_ssesink_publishes_to_broker():
    """SSESink.emit → broker.publish。"""
    broker = TaskBroker()
    sink = SSESink("t1", broker)
    q = await broker.subscribe("t1")
    await sink.emit("t1", {"type": "report_ready", "version": 1})
    assert (await q.get())["version"] == 1


# ===== event_stream 生成器（直接测，不经 HTTP）=====
async def test_event_stream_yields_data_line():
    """有事件 → yield 'data: {json}\\n\\n'。"""
    broker = TaskBroker()
    q = await broker.subscribe("t1")
    await broker.publish("t1", {"type": "status", "state": "INTENT"})

    gen = event_stream(q, heartbeat=10, broker=broker, task_id="t1")
    line = await gen.__anext__()
    assert line.startswith("data: ")
    payload = json.loads(line[len("data: ") :].strip())
    assert payload["state"] == "INTENT"
    # 断连清理
    await gen.aclose()


async def test_event_stream_yields_heartbeat_ping():
    """无事件 + 超时 → yield ': ping\\n\\n'。"""
    broker = TaskBroker()
    q = await broker.subscribe("t1")
    gen = event_stream(q, heartbeat=0.05, broker=broker, task_id="t1")
    line = await gen.__anext__()
    assert line == ": ping\n\n"
    await gen.aclose()


async def test_event_stream_unsubscribes_on_close():
    """生成器关闭（断连）→ broker.unsubscribe 清理订阅。

    须先 __anext__ 让生成器进入 try 体并悬挂于 yield，aclose 才会触发 finally。
    """
    broker = TaskBroker()
    q = await broker.subscribe("t1")
    assert "t1" in broker._subscribers  # 订阅中

    await broker.publish("t1", {"type": "status", "state": "INTENT"})
    gen = event_stream(q, heartbeat=10, broker=broker, task_id="t1")
    await gen.__anext__()  # 消费 data 行，生成器悬挂于下一轮 yield（在 try 内）
    await gen.aclose()  # 模拟断连 → GeneratorExit → finally
    # 订阅集合应已清空
    assert broker._subscribers.get("t1") is None


# ===== SSE HTTP 端点 =====
async def test_sse_endpoint_404(client):
    """SSE 端点：任务不存在 → 404（非流式，经 ASGITransport 可测）。"""
    r = await client.get("/api/v1/tasks/nonexistent/events")
    assert r.status_code == 404


class _FakeRequest:
    """最小 Request 替身：仅暴露 app.state（sse_endpoint 用到）。"""

    def __init__(self, app):
        self.app = app


async def test_sse_endpoint_constructs_streaming_response(app, db):
    """任务存在 → sse_endpoint 返回 StreamingResponse（text/event-stream + 缓冲头）。

    直接调用路由函数（不经 ASGITransport），避免无限 body 阻塞；只校验响应构造。
    """
    from starlette.responses import StreamingResponse

    t = await db.create_task("Coze", None, None)
    resp = await sse_endpoint(t.id, _FakeRequest(app))
    assert isinstance(resp, StreamingResponse)
    assert resp.media_type == "text/event-stream"
    assert resp.headers["Cache-Control"] == "no-cache"
    assert resp.headers["X-Accel-Buffering"] == "no"
    # body 是 event_stream 生成器，不 drain
    assert resp.body_iterator is not None
    # 清理刚建立的订阅
    app.state.broker.unsubscribe(t.id, resp.body_iterator)
