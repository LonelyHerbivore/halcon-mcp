#!/usr/bin/env bash
# 将本项目的所有构建/测试中间产物约束在 D:\Halcon MCP 之内，避免写入 C 盘。
# 用法：source scripts/env.sh
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export PROJECT_ROOT

export TEMP="$PROJECT_ROOT/tmp"
export TMP="$PROJECT_ROOT/tmp"
export TMPDIR="$PROJECT_ROOT/tmp"
export PYTHONPYCACHEPREFIX="$PROJECT_ROOT/.cache/pycache"
export PIP_CACHE_DIR="$PROJECT_ROOT/.cache/pip"
export UV_CACHE_DIR="$PROJECT_ROOT/.cache/uv"
export PLAYWRIGHT_BROWSERS_PATH="$PROJECT_ROOT/.cache/ms-playwright"

# 打包工具
export PYINSTALLER_CONFIG_DIR="$PROJECT_ROOT/.cache/pyinstaller"

mkdir -p "$TEMP" "$PYTHONPYCACHEPREFIX" "$PIP_CACHE_DIR" "$UV_CACHE_DIR" "$PYINSTALLER_CONFIG_DIR"

VENV_PY="$PROJECT_ROOT/.venv/Scripts/python.exe"
if [ -x "$VENV_PY" ]; then
  export PYTHON="$VENV_PY"
else
  export PYTHON="python"
fi

echo "[env] PROJECT_ROOT=$PROJECT_ROOT"
echo "[env] TEMP=$TEMP"
echo "[env] PYTHON=$PYTHON"
