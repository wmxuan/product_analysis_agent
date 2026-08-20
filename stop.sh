#!/usr/bin/env bash
# 停止后台服务（uvicorn + 可选 vite dev）
# 用法：bash stop.sh
set -euo pipefail

cd "$(dirname "$0")"

PYBIN=".venv/bin/python"

stop_pidfile() {
    local pidfile="$1" name="$2"
    if [ -f "${pidfile}" ]; then
        local pid
        pid="$(cat "${pidfile}" 2>/dev/null || true)"
        if [ -n "${pid}" ] && kill -0 "${pid}" 2>/dev/null; then
            echo "==> 停止 ${name}（PID ${pid}）"
            kill "${pid}" 2>/dev/null || true
            for _ in $(seq 1 10); do
                kill -0 "${pid}" 2>/dev/null || break
                sleep 0.3
            done
            kill -0 "${pid}" 2>/dev/null && { echo "    未在 3s 内退出，强制结束"; kill -9 "${pid}" 2>/dev/null || true; }
        else
            echo "==> ${name} 未在运行（PID 文件过期）"
        fi
        rm -f "${pidfile}"
    fi
}

stop_pidfile "data/uvicorn.pid" "uvicorn"

# 前端 vite dev（开发模式）：按进程名匹配（无 PID 文件）
if command -v pgrep >/dev/null 2>&1; then
    vite_pids="$(pgrep -f 'vite' 2>/dev/null || true)"
    if [ -n "${vite_pids}" ]; then
        echo "==> 停止 vite dev（PID ${vite_pids//$'\n'/ }）"
        echo "${vite_pids}" | xargs kill 2>/dev/null || true
    fi
fi

# 兜底：按 uvicorn app.main:app 匹配残留进程
if command -v pgrep >/dev/null 2>&1; then
    uv_pids="$(pgrep -f 'uvicorn app.main:app' 2>/dev/null || true)"
    if [ -n "${uv_pids}" ]; then
        echo "==> 清理残留 uvicorn（PID ${uv_pids//$'\n'/ }）"
        echo "${uv_pids}" | xargs kill 2>/dev/null || true
    fi
fi

echo "✅ 已停止"
