#!/usr/bin/env bash
# 工程自检入口（G0 可重复验证）：静态检查 + 单元测试 + 技术探针。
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

run "ruff"        "$BIN/ruff.exe" check src tests scripts packaging
run "mypy"        "$BIN/mypy.exe"
run "pytest"      "$PY" -m pytest -q
# 不带路径参数：探针自建 tmp/m0-probe/run-*/ 并在结束后自动清理。
run "acl-probe"   "$PY" -m halcon_mcp.security.probe
run "mcp-sdk"     "$PY" scripts/probe_mcp_sdk.py
run "cli"         "$PY" -m halcon_mcp.cli.main --version

echo
if [ "$STATUS" -eq 0 ]; then echo "ALL CHECKS PASSED"; else echo "CHECKS FAILED"; fi
exit "$STATUS"
