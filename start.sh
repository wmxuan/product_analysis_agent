#!/usr/bin/env bash
# 一键启动（M5 后完整；当前为占位）
# 计划：启动后端 API + 前端 dev server
set -euo pipefail

cd "$(dirname "$0")"

if [ ! -d ".venv" ]; then
    echo "==> [错误] 未找到 .venv，请先运行：bash install.sh" >&2
    exit 1
fi

echo "==> start.sh 占位：将在 M5 完成后端 + 前端一键启动"
echo "    当前阶段（M0）请手动运行后端（M4 实现后）："
echo "    source .venv/bin/activate && uvicorn app.api.main:app --reload"
