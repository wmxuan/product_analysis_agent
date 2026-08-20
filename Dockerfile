# 多阶段构建：① 前端 Vite 产物 → ② 后端 Python 运行时
# 设计要点：
#   - 后端以源码树运行（PYTHONPATH=/app/backend），使 main.py 的 static 目录
#     （Path(__file__).parent / "static"）能命中拷入的前端 dist → SPA fallback 生效。
#     pip install . 仅用于拉取依赖（fastapi/uvicorn/...），源码树由 PYTHONPATH 优先解析。
#   - data 卷挂载到 /data，SQLite/日志持久化（容器重建不丢 settings 表里的 Key）。

# ===== 阶段 1：构建前端 =====
FROM node:20-alpine AS frontend
WORKDIR /build
# 先装依赖（利用 layer 缓存）
COPY frontend/package*.json ./
RUN npm ci
# 再拷源码构建
COPY frontend/ ./
RUN npm run build

# ===== 阶段 2：后端运行时 =====
FROM python:3.11-slim
WORKDIR /app

# 依赖（pyproject 声明，pip install . 解析）
COPY pyproject.toml ./
COPY backend/ ./backend/
RUN pip install --no-cache-dir .

# 前端构建产物 → 后端静态托管目录（main.py _mount_spa 读取此处）
COPY --from=frontend /build/dist ./backend/app/static

# 运行环境
ENV PYTHONPATH=/app/backend \
    DB_PATH=/data/agent.db \
    LOG_DIR=/data/logs \
    PYTHONUNBUFFERED=1
WORKDIR /app/backend
EXPOSE 8000

# 健康检查（生产同源监控）
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health',timeout=3).status==200 else 1)"

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
