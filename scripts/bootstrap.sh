#!/usr/bin/env bash
# 一次性初始化：创建项目内虚拟环境，并按 uv.lock 精确安装依赖。
#
# 与旧版 `uv pip install -e ".[dev]"` 的区别：`uv sync --locked` 会
#   1) 校验 uv.lock 与 pyproject.toml 一致（不一致直接失败，不会静默解析新版本）；
#   2) 按 uv.lock 的版本与哈希安装，不重新求解；
#   3) 把 .venv 同步为锁文件描述的状态（多余包会被移除）。
set -euo pipefail

source "$(dirname "${BASH_SOURCE[0]}")/env.sh"
cd "$PROJECT_ROOT"

command -v uv >/dev/null 2>&1 || { echo "需要 uv（https://docs.astral.sh/uv/）" >&2; exit 1; }

# 固定解释器版本：pyproject 声明 requires-python>=3.11，但开发/CI 以 3.12 为基线。
PYTHON_VERSION="${HALCON_MCP_PYTHON:-3.12}"

uv sync --locked --extra dev --python "$PYTHON_VERSION"

echo "[bootstrap] done. Activate: source .venv/Scripts/activate"
