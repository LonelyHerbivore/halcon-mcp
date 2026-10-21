#!/usr/bin/env bash
# 一次性初始化：创建项目内虚拟环境并安装锁定依赖。
set -euo pipefail

source "$(dirname "${BASH_SOURCE[0]}")/env.sh"
cd "$PROJECT_ROOT"

command -v uv >/dev/null 2>&1 || { echo "需要 uv（https://docs.astral.sh/uv/）" >&2; exit 1; }

uv venv .venv --python 3.12
uv pip install --python ".venv/Scripts/python.exe" -e ".[dev]"
echo "[bootstrap] done. Activate: source .venv/Scripts/activate"
