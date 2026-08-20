#!/usr/bin/env bash
# 一键启动：后端 uvicorn（+ 可选前端 Vite dev）→ 自动打开浏览器
# 用法：bash start.sh
#   可选环境变量：
#     PORT=8000         后端端口（默认 8000）
#     DEV=1             强制双进程开发模式（后端 :8000 + 前端 :5173）
#     FOREGROUND=1      前台运行（默认后台 nohup，终端关闭不退出）
set -euo pipefail

cd "$(dirname "$0")"

PORT="${PORT:-8000}"
URL="http://localhost:${PORT}"

if [ ! -d ".venv" ]; then
    echo "==> [错误] 未找到 .venv，请先运行：bash install.sh" >&2
    exit 1
fi

# ===== Key 检查（首次运行引导）=====
key_from_env() {
    if [ -f ".env" ]; then
        # 读取 .env 里的 DEEPSEEK_API_KEY（忽略注释与空行）
        grep -E "^DEEPSEEK_API_KEY=.+" .env 2>/dev/null | head -1 | cut -d= -f2- || true
    fi
}
DK="$(key_from_env || true)"
if [ -z "${DK}" ]; then
    cat <<'EOF'
============================================================
首次使用引导
  当前未配置 DeepSeek Key，将以 demo（mock）模式启动：
  · 可完整体验 UI 流程（研究/报告/反馈/知识库）
  · 不消耗真实 token
  如需真实研究能力：
  · 方式一：编辑 .env 填入 DEEPSEEK_API_KEY
  · 方式二：启动后在浏览器「设置」页配置 Key + 切换 Agent 模式
            （Key 持久化到 data 卷，重启/容器重建不丢失）
============================================================
EOF
fi

mkdir -p data data/logs

# ===== 选择启动模式 =====
HAS_DIST=0
[ -f "frontend/dist/index.html" ] && HAS_DIST=1

# 后台启动 uvicorn（nohup + PID 文件，终端关闭不退出）
PYBIN=".venv/bin/python"
PID_FILE="data/uvicorn.pid"
LOG_FILE="data/logs/uvicorn.log"

start_backend() {
    if [ -f "${PID_FILE}" ] && kill -0 "$(cat "${PID_FILE}")" 2>/dev/null; then
        echo "==> 后端已在运行（PID $(cat "${PID_FILE}")），如需重启请先 bash stop.sh"
        return 0
    fi
    echo "==> 启动后端 uvicorn → ${URL}"
    nohup "${PYBIN}" -m uvicorn app.main:app --host 0.0.0.0 --port "${PORT}" \
        >"${LOG_FILE}" 2>&1 &
    echo $! >"${PID_FILE}"
    echo "    日志：${LOG_FILE}（PID $(cat "${PID_FILE}")）"
}

wait_backend_up() {
    for _ in $(seq 1 30); do
        if curl -sf "${URL}/api/v1/health" >/dev/null 2>&1; then
            echo "    后端就绪：${URL}/api/v1/health"
            return 0
        fi
        sleep 0.5
    done
    echo "    [警告] 后端 30s 内未就绪，请查日志：${LOG_FILE}" >&2
    return 1
}

open_browser() {
    if command -v open >/dev/null 2>&1; then
        open "${URL}" 2>/dev/null || true
    elif command -v xdg-open >/dev/null 2>&1; then
        xdg-open "${URL}" 2>/dev/null || true
    fi
}

if [ -n "${DEV:-}" ] || [ "${HAS_DIST}" = "0" ]; then
    # ===== 开发模式：后端 + 前端 Vite dev（:5173，proxy /api→:8000）=====
    if [ "${HAS_DIST}" = "0" ]; then
        echo "==> 未发现 frontend/dist，进入开发模式（后端 + 前端 Vite dev）"
        echo "    若需单端口生产模式，请先构建前端：cd frontend && npm run build"
    fi
    start_backend
    wait_backend_up || true
    if [ -d "frontend/node_modules" ]; then
        echo "==> 启动前端 Vite dev → http://localhost:5173"
        (cd frontend && nohup npm run dev >"../data/logs/vite.log" 2>&1 &) || true
        echo "    前端日志：data/logs/vite.log"
        echo "    浏览器请访问前端地址（已代理 /api → 后端）"
        open_browser  # DEV 下打开前端更合适，但 dev server 端口固定 5173
        (command -v open >/dev/null && open "http://localhost:5173" 2>/dev/null) || true
    else
        echo "==> [提示] 前端依赖未安装，仅后端 API 可用（:8000）"
        echo "    如需前端 UI：cd frontend && npm install && npm run dev"
        open_browser
    fi
else
    # ===== 生产模式：单端口（后端托管前端 dist + SPA fallback）=====
    echo "==> 检测到前端构建产物，单端口生产模式"
    start_backend
    wait_backend_up || true
    open_browser
fi

cat <<EOF

✅ 已启动 → ${URL}
   停止：bash stop.sh    （或 kill \$(cat data/uvicorn.pid)）
   日志：data/logs/
EOF
