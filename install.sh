#!/usr/bin/env bash
# 一键安装：创建虚拟环境 + 安装依赖（含 dev）
# 用法：bash install.sh
# 可选：PYTHON=python3.13 bash install.sh  指定解释器
set -euo pipefail

cd "$(dirname "$0")"

# 探测 Python >=3.10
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
# 注意：与变量名相邻时使用 ${PYTHON_BIN} 花括号形式，避免多字节字符干扰变量名解析
echo "==> 使用 Python：$("${PYTHON_BIN}" --version)（${PYTHON_BIN}）"

echo "==> 创建虚拟环境 .venv"
"${PYTHON_BIN}" -m venv .venv

echo "==> 升级 pip"
.venv/bin/python -m pip install --upgrade pip

echo "==> 安装依赖（含 dev）"
.venv/bin/python -m pip install -e ".[dev]"

cat <<'EOF'

✅ 开发环境就绪
   激活环境：source .venv/bin/activate
   运行测试：pytest
   代码检查：ruff check backend/
   启动应用：bash start.sh（M5 后完整）
EOF
