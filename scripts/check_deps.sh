#!/usr/bin/env bash
# G0 依赖门禁：uv 可用性 + uv.lock 一致性 + .venv 与锁同步（M0 第二轮补丁）。
#
# 单独成脚本的原因：tests/test_lock_sync.py 依赖 uv，缺 uv 时 pytest 只能 skip，
# 而 pytest 对「有 skip」返回 0，check.sh 会在「锁约束完全未被验证」时仍报
# ALL CHECKS PASSED。本脚本把「uv 必须存在」做成显式门禁：缺失即非 0 退出。
#
# 关于 PATH 差异：不同运行器（Claude Code 终端 / WebCodex run_process）继承的
# PATH 不一致，uv 可能「已安装但不在 PATH」。env.sh 会在 PATH 缺失时到标准用户级
# 安装位置只读探测并前插；本脚本据此判定，绝不下载、不安装任何软件。
set -uo pipefail

source "$(dirname "${BASH_SOURCE[0]}")/env.sh"
cd "$PROJECT_ROOT"

if ! command -v uv >/dev/null 2>&1; then
  echo "[FAIL] 未找到 uv：依赖锁定门禁（uv.lock）无法执行" >&2
  cat >&2 <<'EOF'

  本项目用 pyproject.toml + uv.lock 精确锁定依赖，uv 是唯一的安装/锁校验工具。
  本门禁在缺 uv 时必定失败——这是有意的：缺 uv 时 tests/test_lock_sync.py 会全部
  skip，pytest 对 skip 返回 0，从而把「锁未被验证」误报为通过。

  已查找的位置：PATH、$HOME/.local/bin、$HOME/.cargo/bin、
  %LOCALAPPDATA%\Microsoft\WinGet\Links、%LOCALAPPDATA%\Programs\uv。

  修复方式（不写 C 盘，不全局 pip 安装）：
    1. 检查是否已安装：uv --version
    2. 已安装但不在 PATH：export PATH="<uv 所在目录>:$PATH"
       （或设置 HALCON_MCP_UV=<uv 可执行文件绝对路径>）
    3. 未安装：由用户自行安装官方 uv（如 winget install astral-sh.uv，
       或从 https://docs.astral.sh/uv/ 获取官方二进制）。
  M0 基线版本：uv 0.11.3；安装后重跑 bash scripts/check.sh。
EOF
  echo
  echo "DEPENDENCY GATE FAILED"
  exit 1
fi

echo "[info] uv=$(command -v uv)  $(uv --version 2>&1 | head -n 1)"

STATUS=0

step() {
  local name="$1"; shift
  echo
  echo "--- $name ---"
  if "$@"; then echo "[PASS] $name"; else echo "[FAIL] $name"; STATUS=1; fi
}

step "uv lock --check --offline" uv lock --check --offline
step "uv sync --locked --extra dev --check --offline" \
  uv sync --locked --extra dev --check --offline

echo
if [ "$STATUS" -eq 0 ]; then echo "DEPENDENCY GATE PASSED"; else echo "DEPENDENCY GATE FAILED"; fi
exit "$STATUS"
