"""FastAPI 应用装配（PRD §3.2 控制台后端 + §6 部署）。

- CORS（开发期 *，M6 同域部署可收紧）
- app.state 挂 settings/db/broker/task_manager（路由从 state 取，注入而非全局）
- 生命周期：startup → db.init + task_manager.on_startup（重启恢复）
- 4 个路由 + SSE + 健康检查
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes_knowledge import router as knowledge_router
from app.api.routes_research import router as research_router
from app.api.routes_tasks import router as tasks_router
from app.api.sse import TaskBroker
from app.api.sse import router as sse_router
from app.api.task_manager import TaskManager
from app.infra.config import get_settings
from app.infra.db import Database
from app.infra.logger import setup_logger


@asynccontextmanager
async def lifespan(app: FastAPI):
    """startup：db.init + 重启恢复；shutdown：关连接。"""
    s = get_settings()
    setup_logger(s.LOG_LEVEL, s.LOG_DIR)

    db: Database = app.state.db
    if db is None:
        db = Database(s.DB_PATH)
        app.state.db = db
    if db._conn is None:  # 测试已注入 open db 时跳过 init
        await db.init()

    app.state.broker = TaskBroker()
    app.state.task_manager = TaskManager(app.state.broker, asyncio.Semaphore(s.MAX_CONCURRENCY), db)
    await app.state.task_manager.on_startup()

    yield

    await db.close()


def create_app(db: Database | None = None) -> FastAPI:
    """构造 FastAPI 应用。

    db=None → 生产用 settings.DB_PATH（lifespan init）；
    db=<open db> → 测试注入（lifespan 跳过 init，复用连接）。
    """
    app = FastAPI(title="竞品研究 Agent", version="0.4.0", lifespan=lifespan)
    app.state.db = db

    # CORS（开发期放开；M6 同域部署收紧 origins）
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(research_router)
    app.include_router(tasks_router)
    app.include_router(knowledge_router)
    app.include_router(sse_router)

    @app.get("/", tags=["health"])
    async def health() -> dict:
        return {"status": "ok", "service": "competing-products-agent", "version": "0.4.0"}

    return app


app = create_app()
