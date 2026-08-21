"""pytest 共享夹具。

- 每测试重置 Settings 单例缓存，防跨测试污染。
- mock_settings / real_settings：强制 mock 或强制真实（有 Key）模式。
- no_sleep：消除重试退避等待（指数退避 1/2/4 秒 → 0 秒）。
- db：临时 SQLite（WAL）数据库。
- make_mock_httpx：注入 httpx.MockTransport，便于离线测试 search/fetch/embedding。
"""

from __future__ import annotations

import sys
from pathlib import Path

import httpx
import pytest

# 双保险：确保 backend/ 在 sys.path（pyproject 已配 pythonpath）
BACKEND = Path(__file__).resolve().parent.parent
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


@pytest.fixture(autouse=True)
def _reset_settings_cache(monkeypatch, tmp_path):
    """每测试前重置 Settings 单例缓存 + DB_PATH 指向临时空库。

    防跨测试污染 + 避免读到用户 data/agent.db 中持久化的 settings 表覆盖
    （如 mode=agent / deepseek_key），导致测试环境 mock 被翻转。
    """
    monkeypatch.setenv("DB_PATH", str(tmp_path / "test_settings.db"))
    from app.infra.config import reset_settings_cache

    reset_settings_cache()
    yield
    reset_settings_cache()


@pytest.fixture
def mock_settings(monkeypatch, tmp_path):
    """返回强制 mock 模式的 Settings（不触网）。

    DB_PATH 指向临时空库，避免读到用户 data/agent.db 中持久化的
    settings 表覆盖（如 mode=agent）导致 MOCK_MODE 被翻转。
    """
    monkeypatch.setenv("MOCK_MODE", "true")
    monkeypatch.setenv("DB_PATH", str(tmp_path / "mock_settings.db"))
    from app.infra.config import get_settings, reset_settings_cache

    reset_settings_cache()
    return get_settings()


@pytest.fixture
def real_settings(monkeypatch, tmp_path):
    """返回真实模式（有 Key、非 mock）的 Settings，用于测真实适配器路径。

    仍注入 fake client 离线跑，不触真实 API。
    DB_PATH 指向临时库避免读到用户 settings 表覆盖。
    """
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test-key")
    monkeypatch.setenv("EMBEDDING_API_KEY", "sk-emb-key")
    monkeypatch.setenv("MOCK_MODE", "false")
    monkeypatch.setenv("DB_PATH", str(tmp_path / "real_settings.db"))
    from app.infra.config import get_settings, reset_settings_cache

    reset_settings_cache()
    s = get_settings()
    assert s.is_mock() is False
    return s


@pytest.fixture
def no_sleep():
    """消除重试退避等待的 sleep。"""

    async def _zero(*_args, **_kwargs):
        return None

    return _zero


@pytest.fixture
async def db(tmp_path):
    """临时 SQLite 数据库（WAL）。"""
    from app.infra.db import Database

    d = Database(str(tmp_path / "test.db"))
    await d.init()
    yield d
    await d.close()


@pytest.fixture
def mock_httpx_factory():
    """返回工厂：传入 handler 构造注入 MockTransport 的 httpx.AsyncClient。

    handler 签名：(request: httpx.Request) -> httpx.Response | raise httpx 异常。
    调用方负责 await client.aclose()。
    """

    def _make(handler, *, timeout: float = 10.0) -> httpx.AsyncClient:
        transport = httpx.MockTransport(handler)
        return httpx.AsyncClient(transport=transport, follow_redirects=True, timeout=timeout)

    return _make


# ===== M2 Agent 测试夹具 =====
class FakeLLM:
    """可控 LLM（测试用）。

    - enqueue(schema_cls, *instances)：complete_json 按 schema 返回预设实例（队列，依次弹出）
    - set_raise(err)：complete_json 抛指定异常
    - 无预设且未 raise：用 mock._mock_instance 反射构造（兜底，链路可跑）
    - calls：记录每次调用的 prompt/schema/system/model
    """

    def __init__(self) -> None:
        self._json: dict[str, list] = {}
        self._raise: object | None = None
        self.calls: list[dict] = []

    def enqueue(self, schema_cls: type, *instances: object) -> None:
        self._json.setdefault(schema_cls.__name__, []).extend(instances)

    def set_raise(self, err: object) -> None:
        self._raise = err

    async def complete_json(self, prompt, schema, system="", model=None, temperature=0.3):
        self.calls.append(
            {"prompt": prompt, "schema": schema.__name__, "system": system, "model": model}
        )
        if self._raise is not None:
            raise self._raise
        q = self._json.get(schema.__name__)
        if q:
            return q.pop(0)
        from app.infra.mock import _mock_instance

        return _mock_instance(schema)

    async def complete_text(self, prompt, system="", model=None):
        return "mock text"

    def get_usage_summary(self) -> dict:
        return {}


@pytest.fixture
def fake_llm() -> FakeLLM:
    """可控 LLM：enqueue 设返回值，set_raise 设异常。"""
    return FakeLLM()


@pytest.fixture
def mock_emb(mock_settings):
    """MockEmbeddingClient（确定性向量，维度取自配置）。"""
    from app.infra.mock import MockEmbeddingClient

    return MockEmbeddingClient(mock_settings)


@pytest.fixture
def mock_search():
    """MockSearchAdapter（固定 5 条结果）。"""
    from app.infra.mock import MockSearchAdapter

    return MockSearchAdapter()


@pytest.fixture(autouse=True)
def _reset_tools_deps():
    """每测试重置 tools 依赖缓存，防跨测试污染。"""

    def _reset():
        try:
            from app.agent.tools import reset_dependencies

            reset_dependencies()
        except Exception:
            pass

    _reset()
    yield
    _reset()


# ===== M4 API 测试夹具 =====
@pytest.fixture
async def app(mock_settings, db):
    """FastAPI 应用（注入测试 db，mock 模式）。

    ASGITransport 不跑 lifespan，故手动初始化 app.state（broker/task_manager + on_startup）。
    """
    import asyncio

    from app.api.sse import TaskBroker
    from app.api.task_manager import TaskManager
    from app.infra.config import get_settings
    from app.main import create_app

    application = create_app(db=db)
    application.state.broker = TaskBroker()
    application.state.task_manager = TaskManager(
        application.state.broker,
        asyncio.Semaphore(get_settings().MAX_CONCURRENCY),
        db,
    )
    await application.state.task_manager.on_startup()
    yield application
    # 清理残留后台任务，防事件循环告警
    tm = application.state.task_manager
    for t in list(tm._tasks.values()):
        t.cancel()
    for t in list(tm._tasks.values()):
        try:
            await t
        except BaseException:  # noqa: BLE001
            pass


@pytest.fixture
async def client(app):
    """httpx AsyncClient（ASGITransport，不走真实网络）。"""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def poll_status(client, task_id, target, timeout=10.0):
    """轮询任务状态直到 target（或超时）。返回最终任务 dict。"""
    import asyncio

    deadline = asyncio.get_event_loop().time() + timeout
    last = None
    while asyncio.get_event_loop().time() < deadline:
        r = await client.get(f"/api/v1/tasks/{task_id}")
        last = r.json()
        if last.get("status") in (target if isinstance(target, (set, tuple)) else (target,)):
            return last
        await asyncio.sleep(0.05)
    return last
