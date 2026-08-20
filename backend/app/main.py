"""FastAPI 应用装配（PRD §3.2 控制台后端 + §6 部署）。

- CORS（开发期 *）
- app.state 挂 db/broker/task_manager（注入而非全局）
- 生命周期：startup → db.init + task_manager.on_startup（重启恢复）
- 5 个路由（research/tasks/knowledge/sse/settings）+ 健康检查
- 生产：托管前端 dist（StaticFiles）+ SPA fallback（前端路由刷新不白屏）
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.routes_knowledge import router as knowledge_router
from app.api.routes_research import router as research_router
from app.api.routes_settings import router as settings_router
from app.api.routes_tasks import router as tasks_router
from app.api.sse import TaskBroker
from app.api.sse import router as sse_router
from app.api.task_manager import TaskManager
from app.infra.config import get_settings
from app.infra.db import Database
from app.infra.logger import setup_logger

VERSION = "1.0.0"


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


def _mount_spa(app: FastAPI) -> None:
    """生产：托管前端构建产物 + SPA fallback（未匹配路由回退 index.html）。

    候选静态目录（按顺序探测 index.html）：
      1) backend/app/static —— Docker：Dockerfile 把 frontend/dist 拷入此处
      2) 项目根 frontend/dist —— 本地 npm run build 产物（无需手动拷贝）
    dev 无构建产物时跳过（前端由 Vite 5173 提供，后端纯 API）。
    """
    here = Path(__file__).resolve().parent
    candidates = [
        here / "static",
        here.parent.parent / "frontend" / "dist",
    ]
    static_dir = next((c for c in candidates if (c / "index.html").exists()), None)
    index_html = static_dir / "index.html" if static_dir else None
    if not index_html or not index_html.exists():
        # dev：无前端构建产物，保留根 health
        @app.get("/", tags=["health"])
        async def health() -> dict:
            return {"status": "ok", "service": "competing-products-agent", "version": VERSION}

        return

    # 生产：根路径返回 SPA index；/assets 托管 hashed 产物
    @app.get("/", include_in_schema=False)
    async def _spa_root() -> FileResponse:
        return FileResponse(index_html)

    assets_dir = static_dir / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

    @app.exception_handler(StarletteHTTPException)
    async def spa_fallback(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        # 前端路由（/task/:id、/knowledge 等）直接刷新 → 回退 index.html
        path = request.url.path
        if exc.status_code == 404 and request.method == "GET" and not path.startswith("/api"):
            return FileResponse(index_html)
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)


def create_app(db: Database | None = None) -> FastAPI:
    """构造 FastAPI 应用。

    db=None → 生产用 settings.DB_PATH（lifespan init）；
    db=<open db> → 测试注入（lifespan 跳过 init，复用连接）。
    """
    app = FastAPI(title="竞品研究 Agent", version=VERSION, lifespan=lifespan)
    app.state.db = db

    # CORS（开发期放开；生产同域由前端代理，可收紧）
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
    app.include_router(settings_router)

    # 健康检查（生产同源监控）+ SPA 托管
    @app.get("/api/v1/health", tags=["health"])
    async def health() -> dict:
        return {"status": "ok", "service": "competing-products-agent", "version": VERSION}

    _mount_spa(app)

    return app


app = create_app()
