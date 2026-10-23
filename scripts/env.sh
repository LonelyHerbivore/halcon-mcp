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
# 项目自检脚本与 pytest 的提示文本是中文；Windows 控制台默认代码页（如 cp950 /
# cp936）会让 print 抛 UnicodeEncodeError，把「编码问题」伪装成「测试失败」。
# 统一固定 Python 的 stdio 编码，避免门禁结果依赖终端代码页。
export PYTHONIOENCODING="utf-8"
export PIP_CACHE_DIR="$(to_win "$PROJECT_ROOT/.cache/pip")"
export UV_CACHE_DIR="$(to_win "$PROJECT_ROOT/.cache/uv")"
export PLAYWRIGHT_BROWSERS_PATH="$(to_win "$PROJECT_ROOT/.cache/ms-playwright")"

# 打包工具
export PYINSTALLER_CONFIG_DIR="$(to_win "$PROJECT_ROOT/.cache/pyinstaller")"

mkdir -p "$PROJECT_ROOT/tmp" "$PROJECT_ROOT/.cache/pycache" "$PROJECT_ROOT/.cache/pip" \
  "$PROJECT_ROOT/.cache/uv" "$PROJECT_ROOT/.cache/pyinstaller"

# uv：不同运行器（Claude Code 终端 / WebCodex run_process / 计划任务）继承的
# PATH 不一致，可能「已安装但不在 PATH」。这里只在 PATH 缺 uv 时到标准安装位置
# 查找并前插，绝不下载或安装；找不到就保持原状，由 scripts/check_deps.sh 报错。
# 置 HALCON_MCP_UV_DISCOVERY=off 可关闭自动发现（用于验证缺 uv 时的门禁行为）。
ensure_uv_on_path() {
  command -v uv >/dev/null 2>&1 && return 0
  # 不能写成 `[ ... ] && return 1`：本文件启用了 set -e，条件为假时整条
  # AND 列表返回 1 会直接终止脚本（含调用方），导致发现逻辑永远走不到。
  if [ "${HALCON_MCP_UV_DISCOVERY:-on}" = "off" ]; then
    return 1
  fi
  # HOME / LOCALAPPDATA 在某些运行器（精简环境、计划任务）里可能完全未设置；
  # 本文件启用 set -u，直接展开会以「unbound variable」中止脚本，把
  # check_deps.sh 的可操作诊断彻底吞掉。这里用 :- 给出安全默认值。
  local home_dir localappdata_dir
  home_dir="${HOME:-}"
  if [ -z "$home_dir" ]; then
    home_dir="${USERPROFILE:-}"
    if [ -z "$home_dir" ]; then
      echo "[env] 警告: HOME 与 USERPROFILE 均未设置，跳过用户级 uv 探测" >&2
    fi
  fi
  localappdata_dir="${LOCALAPPDATA:-}"
  if [ -z "$localappdata_dir" ] && [ -n "${home_dir:-}" ]; then
    localappdata_dir="$home_dir/AppData/Local"
    echo "[env] 提示: LOCALAPPDATA 未设置，回退到 $localappdata_dir" >&2
  fi

  local candidate
  for candidate in "${HALCON_MCP_UV:-}" \
    "${home_dir:+$home_dir/.local/bin/uv.exe}" \
    "${home_dir:+$home_dir/.local/bin/uv}" \
    "${home_dir:+$home_dir/.cargo/bin/uv.exe}" \
    "${home_dir:+$home_dir/.cargo/bin/uv}" \
    "${localappdata_dir:+$localappdata_dir/Microsoft/WinGet/Links/uv.exe}" \
    "${localappdata_dir:+$localappdata_dir/Programs/uv/uv.exe}"; do
    [ -n "$candidate" ] && [ -x "$candidate" ] || continue
    # PATH 以 ':' 分隔：直接把 `C:\...\bin` 塞进去会被 ':' 切成两段，必须转成
    # MSYS 的 `/c/...` 形式（cygpath 不可用时退回原值，由后续判定自然失败）。
    local dir
    dir="$(dirname "$candidate")"
    if command -v cygpath >/dev/null 2>&1; then dir="$(cygpath -u "$dir")"; fi
    export PATH="$dir:$PATH"
    return 0
  done
  return 1
}
ensure_uv_on_path || true

VENV_PY="$PROJECT_ROOT/.venv/Scripts/python.exe"
if [ -x "$VENV_PY" ]; then
  export PYTHON="$VENV_PY"
else
  export PYTHON="python"
fi

echo "[env] PROJECT_ROOT=$PROJECT_ROOT"
echo "[env] TEMP=$TEMP"
echo "[env] PYTHON=$PYTHON"
