#!/usr/bin/env bash
# 工程自检入口（可重复验证）：依赖门禁 + 静态检查 + 单元测试 + 技术探针。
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
if [ -d "$PROJECT_ROOT/tests" ]; then
  run "ruff" "$BIN/ruff.exe" check src tests scripts packaging
else
  run "ruff" "$BIN/ruff.exe" check src scripts packaging
fi
run "mypy"        "$BIN/mypy.exe"
# 仓库携带的回归测试始终运行；维护者专用门禁测试按文件存在性运行。
if [ -d "$PROJECT_ROOT/tests" ]; then
  # 门禁自测会再调用 check.sh，HALCON_MCP_GATE_INNER 防止递归。
  if [ ! -f "$PROJECT_ROOT/tests/test_check_gate.py" ]; then
    echo "[SKIP] gate-self-test: tests/test_check_gate.py not present"
  elif [ "${HALCON_MCP_GATE_INNER:-0}" = "1" ]; then
    echo "[SKIP] gate-self-test: nested check"
  else
    run "gate-self-test" "$PY" -m pytest -q tests/test_check_gate.py
  fi
  export HALCON_MCP_STRICT_SKIPS=1
  export HALCON_MCP_GATE_INNER=1
  run "pytest" "$PY" -m pytest -q -rs
  unset HALCON_MCP_STRICT_SKIPS HALCON_MCP_GATE_INNER
else
  echo "[SKIP] local-only tests/ not present; full test gate was not run"
fi
run "mcp-sdk"     "$PY" scripts/probe_mcp_sdk.py
run "cli"         "$PY" -m halcon_mcp.cli.main --version

echo
if [ "$STATUS" -ne 0 ]; then
  echo "CHECKS FAILED"
elif [ -d "$PROJECT_ROOT/tests" ]; then
  echo "ALL CHECKS PASSED"
else
  echo "SOURCE CHECKS PASSED (full tests unavailable in public checkout)"
fi
exit "$STATUS"
