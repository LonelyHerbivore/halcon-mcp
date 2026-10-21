#!/usr/bin/env bash
# 工程自检入口（G0 可重复验证）：依赖门禁 + 静态检查 + 单元测试 + 技术探针。
#
# 依赖门禁先行：缺 uv 时锁文件一致性完全无法验证，必须在跑测试之前显式失败，
# 而不是让 tests/test_lock_sync.py 全部 skip 后仍报 ALL CHECKS PASSED。
set -uo pipefail

source "$(dirname "${BASH_SOURCE[0]}")/env.sh"
cd "$PROJECT_ROOT"

BIN="$PROJECT_ROOT/.venv/Scripts"
PY="$BIN/python.exe"
STATUS=0

run() {
  local name="$1"; shift
  echo
  echo "=== $name ==="
  if "$@"; then
    echo "[PASS] $name"
  else
    echo "[FAIL] $name"
    STATUS=1
  fi
}

run "deps"        bash "$PROJECT_ROOT/scripts/check_deps.sh"
run "ruff"        "$BIN/ruff.exe" check src tests scripts packaging
run "mypy"        "$BIN/mypy.exe"
# 门禁自测：验证「缺 uv 时本脚本必定失败」。它会端到端调用 check.sh，因此内部
# 那次运行带 HALCON_MCP_GATE_INNER=1，用来截断递归（见 tests/conftest.py）。
if [ "${HALCON_MCP_GATE_INNER:-0}" = "1" ]; then
  echo
  echo "=== gate-self-test ==="
  echo "[info] 门禁内部运行，跳过门禁自测（防止递归）"
else
  run "gate-self-test" "$PY" -m pytest -q tests/test_check_gate.py
fi
# 关键模块（锁同步/环境隔离）的 skip 视为 FAIL，避免「少装了 uv 或 bash」被
# pytest 的 0 退出码掩盖成通过；-rs 让被跳过的用例在输出中逐条可见。
export HALCON_MCP_STRICT_SKIPS=1
export HALCON_MCP_GATE_INNER=1
run "pytest"      "$PY" -m pytest -q -rs
unset HALCON_MCP_STRICT_SKIPS HALCON_MCP_GATE_INNER
# 不带路径参数：探针自建 tmp/m0-probe/run-*/ 并在结束后自动清理。
run "acl-probe"   "$PY" -m halcon_mcp.security.probe
run "mcp-sdk"     "$PY" scripts/probe_mcp_sdk.py
run "cli"         "$PY" -m halcon_mcp.cli.main --version

echo
if [ "$STATUS" -eq 0 ]; then echo "ALL CHECKS PASSED"; else echo "CHECKS FAILED"; fi
exit "$STATUS"
