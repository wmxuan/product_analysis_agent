#!/usr/bin/env bash
# 一键安装：Python 虚拟环境 + 后端依赖（含 dev）+ 前端构建（可跳过）
# 用法：bash install.sh
#   可选环境变量：
#     PYTHON=python3.13   指定解释器
#     SKIP_FRONTEND=1     跳过前端构建（仅后端开发时）
#     SKIP_DEV=1          不装 dev 依赖（纯用户模式）
set -euo pipefail

cd "$(dirname "$0")"

# ===== 探测 Python >=3.10 =====
# 说明：系统 `python3` 可能指向旧版（如 macOS 自带 3.7），
# 这里按候选顺序主动寻找满足版本的解释器，优先 3.13（wheel 覆盖最广）。
pick_python() {
    if [ -n "${PYTHON:-}" ] && command -v "${PYTHON}" >/dev/null 2>&1; then
        echo "${PYTHON}"; return 0
    fi
    local c
    for c in python3.13 python3.14 python3.12 python3.11 python3.10 python3; do
        if command -v "${c}" >/dev/null 2>&1 && "${c}" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
            echo "${c}"; return 0
        fi
    done
    return 1
}

PYTHON_BIN="$(pick_python)" || {
    echo "==> [错误] 未找到 Python >=3.10，请安装后再试" >&2
    exit 1
}
echo "==> 使用 Python：$("${PYTHON_BIN}" --version)（${PYTHON_BIN}）"

# ===== 后端：venv + 依赖 =====
echo "==> 创建虚拟环境 .venv"
"${PYTHON_BIN}" -m venv .venv

echo "==> 升级 pip"
.venv/bin/python -m pip install --upgrade pip

if [ -n "${SKIP_DEV:-}" ]; then
    echo "==> 安装依赖（纯用户模式，不含 dev）"
    .venv/bin/python -m pip install -e .
else
    echo "==> 安装依赖（含 dev：pytest/ruff）"
    .venv/bin/python -m pip install -e ".[dev]"
fi

# ===== 前端：构建生产产物（供 start.sh 单端口托管）=====
if [ -z "${SKIP_FRONTEND:-}" ] && command -v npm >/dev/null 2>&1; then
    echo "==> 构建前端（npm install + build）"
    if [ ! -d "frontend/node_modules" ]; then
        (cd frontend && npm install)
    fi
    (cd frontend && npm run build)
    echo "    前端产物：frontend/dist（start.sh 将由后端 :8000 单端口托管）"
elif [ -n "${SKIP_FRONTEND:-}" ]; then
    echo "==> 已跳过前端构建（SKIP_FRONTEND=1）"
    echo "    如需完整 UI，请运行：cd frontend && npm install && npm run build"
else
    echo "==> [警告] 未检测到 npm，跳过前端构建"
    echo "    后端仍可启动（API + mock），但无完整前端 UI；请先安装 Node.js 20+"
fi

# ===== 配置与数据目录 =====
if [ ! -f ".env" ]; then
    echo "==> 创建 .env（从 .env.example 复制）"
    cp .env.example .env
    echo "    请编辑 .env 填入 DeepSeek Key（或启动后用 UI 设置页配置；无 Key 可 mock 模式体验）"
fi

mkdir -p data data/logs

cat <<'EOF'

✅ 安装完成
   启动：bash start.sh            （打开 http://localhost:8000）
   测试：.venv/bin/pytest
   检查：.venv/bin/ruff check backend/
   评测：.venv/bin/python backend/scripts/eval.py --mock
EOF
