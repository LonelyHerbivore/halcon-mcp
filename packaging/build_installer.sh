#!/usr/bin/env bash
# M5 发行构建：PyInstaller 冻结 → 产物审计 → Inno Setup 编译 → 校验。
#
# 用法：
#   bash packaging/build_installer.sh                # 完整构建（冻结 + 编译）
#   bash packaging/build_installer.sh --frozen-only  # 只冻结，不编译安装包
#   bash packaging/build_installer.sh --audit-only   # 只审计已有冻结产物
#
# 可配置项（不写死开发机路径）：
#   HALCON_MCP_ISCC  Inno Setup 编译器路径；默认在 PATH 与常见安装位置查找
#   HALCON_MCP_PY    Python 解释器；默认 .venv/Scripts/python.exe
#
# 安全约束：本脚本**不运行 Setup.exe**、不安装软件、不改系统设置、不注册客户端。
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$PROJECT_ROOT"

MODE="full"
for arg in "$@"; do
  case "$arg" in
    --frozen-only) MODE="frozen" ;;
    --audit-only) MODE="audit" ;;
    -h|--help) sed -n '2,16p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *) echo "[build] 未知参数: $arg" >&2; exit 2 ;;
  esac
done

export PROJECT_ROOT
# shellcheck source=/dev/null
source "$PROJECT_ROOT/scripts/env.sh" >/dev/null

PY="${HALCON_MCP_PY:-$PROJECT_ROOT/.venv/Scripts/python.exe}"
DIST="$PROJECT_ROOT/build/pyinstaller/dist"
WORK="$PROJECT_ROOT/build/pyinstaller/work"
STAGE="$DIST/halcon-mcp"
INSTALLER="$PROJECT_ROOT/dist/HALCON-MCP-$( "$PY" -c 'from halcon_mcp import __version__; print(__version__)' )-Setup.exe"
STATUS=0

step() { echo; echo "=== $1 ==="; }
fail() { echo "[FAIL] $1" >&2; STATUS=1; }

if [ "$MODE" != "audit" ]; then
  step "frozen (PyInstaller)"
  if [ ! -x "$PY" ]; then
    fail "缺少 Python 解释器: $PY（先运行 bash scripts/bootstrap.sh）"
  elif ! "$PY" -c "import PyInstaller" >/dev/null 2>&1; then
    fail "未安装 PyInstaller。运行: uv sync --locked --extra packaging"
  else
    rm -rf "$STAGE"
    # 给 .spec 时只能用 distpath/workpath（specpath 是 makespec 专用选项）。
    if "$PY" -m PyInstaller --noconfirm --clean \
        --distpath "$DIST" --workpath "$WORK" \
        "$PROJECT_ROOT/packaging/halcon-mcp.spec"; then
      echo "[PASS] frozen: $STAGE"
    else
      fail "PyInstaller 冻结失败"
    fi
  fi
fi

step "audit (不含 HALCON 受限内容)"
if [ -d "$STAGE" ]; then
  if "$PY" -m halcon_mcp.packaging audit "$STAGE" \
      --runtime-python "${HALCON_MCP_RUNTIME_PYTHON:-$PY}"; then
    echo "[PASS] audit"
  else
    fail "产物审计未通过"
  fi
else
  fail "冻结产物不存在: $STAGE"
fi

step "licenses (运行时依赖许可证)"
if "$PY" -m halcon_mcp.packaging licenses; then
  echo "[PASS] licenses"
else
  fail "运行时依赖许可证审计未通过（强著佐权或未知许可证需人工决策）"
fi

if [ "$MODE" = "full" ]; then
  step "runtime Worker E2E (冻结程序 + 外部 HALCON Python)"
  RUNTIME_PY="${HALCON_MCP_RUNTIME_PYTHON:-$PROJECT_ROOT/.venv-runtime/Scripts/python.exe}"
  if [ ! -x "$RUNTIME_PY" ]; then
    fail "缺少真实 HALCON Runtime Python: $RUNTIME_PY（须验证发行版 Worker 才能编译 Setup.exe）"
  elif "$PY" "$PROJECT_ROOT/scripts/probe_frozen_runtime.py" \
      --exe "$STAGE/halcon-mcp.exe" --runtime-python "$RUNTIME_PY"; then
    echo "[PASS] frozen Runtime Worker: imports + validate + run/observe + HALCON #3022 负向回归"
  else
    fail "冻结版真实 HDevelop 正向/负向链路失败，拒绝编译安装包"
  fi
  if [ "$STATUS" -ne 0 ]; then
    echo "PACKAGING_BUILD: FAIL (release gate)"
    exit "$STATUS"
  fi
  step "compile (Inno Setup)"
  ISCC="${HALCON_MCP_ISCC:-}"
  if [ -z "$ISCC" ]; then
    for candidate in "$(command -v ISCC.exe 2>/dev/null || true)" \
      "/f/Inno Setup 6/ISCC.exe" "/c/Program Files (x86)/Inno Setup 6/ISCC.exe" \
      "/c/Program Files/Inno Setup 6/ISCC.exe"; do
      if [ -n "$candidate" ] && [ -x "$candidate" ]; then ISCC="$candidate"; break; fi
    done
  fi
  if [ -z "$ISCC" ]; then
    fail "未找到 Inno Setup 编译器；设置 HALCON_MCP_ISCC=<ISCC.exe 路径>"
  else
    version="$("$PY" -c 'from halcon_mcp import __version__; print(__version__)')"
    # MSYS 会把 `/DMyAppVersion=...` 当成路径转换成 `D:\...`，编译器就会看到
    # 两个“脚本文件名”。必须禁用路径转换并传 Windows 形式脚本路径。
    if MSYS_NO_PATHCONV=1 "$ISCC" "/DMyAppVersion=$version" \
        "$(cygpath -w "$PROJECT_ROOT/packaging/halcon-mcp.iss" 2>/dev/null || printf '%s' "$PROJECT_ROOT/packaging/halcon-mcp.iss")"; then
      echo "[PASS] compile: $INSTALLER"
    else
      fail "Inno Setup 编译失败"
    fi
  fi
fi

step "artifacts"
if [ -f "$INSTALLER" ]; then
  size=$(stat -c %s "$INSTALLER")
  sha=$("$PY" -c "import hashlib,sys;print(hashlib.sha256(open(sys.argv[1],'rb').read()).hexdigest())" "$INSTALLER")
  echo "installer=$INSTALLER"
  echo "bytes=$size"
  echo "sha256=$sha"
  echo "signed=no (未签名；数字签名不作为 v1 交付项)"
  # 发行清单：冻结产物逐文件哈希 + 安装包哈希 + 签名状态，供发布核对。
  if "$PY" -m halcon_mcp.packaging manifest \
      --frozen "$STAGE" --installer "$INSTALLER" \
      --out "$PROJECT_ROOT/dist/release-manifest.json" >/dev/null; then
    echo "[PASS] manifest: $PROJECT_ROOT/dist/release-manifest.json"
  else
    fail "发行清单生成失败"
  fi
else
  echo "[info] 尚未生成安装包（--frozen-only / --audit-only 或编译未通过）"
fi

echo
if [ "$STATUS" -eq 0 ]; then echo "PACKAGING_BUILD: PASS"; else echo "PACKAGING_BUILD: FAIL"; fi
exit "$STATUS"
