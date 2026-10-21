#!/usr/bin/env bash
# 将本项目的所有构建/测试中间产物约束在 D:\Halcon MCP 之内，避免写入 C 盘。
# 用法：source scripts/env.sh
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export PROJECT_ROOT

# Windows 原生程序（python.exe / uv.exe / pyinstaller.exe）不认 MSYS 路径，
# 必须用 cygpath 转成 D:\... 形式，否则会按当前驱动器解析成 D:\d\...
to_win() {
  if command -v cygpath >/dev/null 2>&1; then cygpath -w "$1"; else printf '%s' "$1"; fi
}

export TEMP="$(to_win "$PROJECT_ROOT/tmp")"
export TMP="$TEMP"
export TMPDIR="$TEMP"
export PYTHONPYCACHEPREFIX="$(to_win "$PROJECT_ROOT/.cache/pycache")"
export PIP_CACHE_DIR="$(to_win "$PROJECT_ROOT/.cache/pip")"
export UV_CACHE_DIR="$(to_win "$PROJECT_ROOT/.cache/uv")"
export PLAYWRIGHT_BROWSERS_PATH="$(to_win "$PROJECT_ROOT/.cache/ms-playwright")"

# 打包工具
export PYINSTALLER_CONFIG_DIR="$(to_win "$PROJECT_ROOT/.cache/pyinstaller")"

mkdir -p "$PROJECT_ROOT/tmp" "$PROJECT_ROOT/.cache/pycache" "$PROJECT_ROOT/.cache/pip" \
  "$PROJECT_ROOT/.cache/uv" "$PROJECT_ROOT/.cache/pyinstaller"

VENV_PY="$PROJECT_ROOT/.venv/Scripts/python.exe"
if [ -x "$VENV_PY" ]; then
  export PYTHON="$VENV_PY"
else
  export PYTHON="python"
fi

echo "[env] PROJECT_ROOT=$PROJECT_ROOT"
echo "[env] TEMP=$TEMP"
echo "[env] PYTHON=$PYTHON"
