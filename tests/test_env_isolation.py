"""缓存/临时目录隔离的自动回归测试。

约束来源：AGENTS.md「不向 C 盘放任何项目文件、缓存、测试结果」。
本测试不触碰项目外目录，只断言脚本与 conftest 导出的路径落在项目根内。
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ENV_SCRIPT = PROJECT_ROOT / "scripts" / "env.sh"

ISOLATED_VARS = (
    "TEMP",
    "TMP",
    "TMPDIR",
    "PYTHONPYCACHEPREFIX",
    "PIP_CACHE_DIR",
    "UV_CACHE_DIR",
    "PYINSTALLER_CONFIG_DIR",
)


def _bash() -> str:
    found = shutil.which("bash")
    if not found:
        pytest.skip("需要 bash（Git Bash）来验证 env.sh")
    return found


def test_env_script_points_all_caches_inside_project() -> None:
    script = (
        f'source "{ENV_SCRIPT.as_posix()}" >/dev/null 2>&1; '
        + "; ".join(f'printf "%s=%s\\n" {name} "${name}"' for name in ISOLATED_VARS)
    )
    proc = subprocess.run([_bash(), "-c", script], capture_output=True, text=True, check=True)
    values = dict(line.split("=", 1) for line in proc.stdout.strip().splitlines() if "=" in line)

    root = str(PROJECT_ROOT).lower()
    for name in ISOLATED_VARS:
        assert name in values, f"env.sh 未导出 {name}"
        resolved = os.path.normcase(os.path.abspath(values[name]))
        assert resolved.startswith(root), f"{name} 指向项目外: {values[name]}"


def test_conftest_redirects_temp_inside_project() -> None:
    temp = os.environ.get("TEMP", "")
    tmp = os.environ.get("TMP", "")
    root = os.path.normcase(str(PROJECT_ROOT))
    assert os.path.normcase(os.path.abspath(temp)).startswith(root), f"TEMP 在项目外: {temp}"
    assert os.path.normcase(os.path.abspath(tmp)).startswith(root), f"TMP 在项目外: {tmp}"


def test_env_script_exports_windows_style_paths() -> None:
    """MSYS 路径（/d/...）传给 python.exe/uv.exe 会被解析成 D:\\d\\...。

    旧版 env.sh 就因此把 TEMP 指到了不存在的 `D:\\d\\Halcon MCP\\tmp`。
    这里断言导出值是 Windows 绝对路径，而不是仅断言「看起来像项目内」。
    """
    script = (
        f'source "{ENV_SCRIPT.as_posix()}" >/dev/null 2>&1; '
        + "; ".join(f'printf "%s=%s\\n" {name} "${name}"' for name in ISOLATED_VARS)
    )
    proc = subprocess.run([_bash(), "-c", script], capture_output=True, text=True, check=True)
    values = dict(line.split("=", 1) for line in proc.stdout.strip().splitlines() if "=" in line)
    for name in ISOLATED_VARS:
        value = values[name]
        assert not value.startswith("/"), f"{name} 仍是 MSYS 路径: {value}"
        assert len(value) > 2 and value[1] == ":", f"{name} 不是 Windows 绝对路径: {value}"


def test_temp_write_actually_lands_inside_project() -> None:
    """不仅是变量值：真实写一个临时文件，确认物理落盘在项目内。

    注意 `tempfile.gettempdir()` 会缓存首次结果，只改 TEMP/TMP 环境变量不足以
    生效；conftest 必须同时覆盖 `tempfile.tempdir`，否则未 source env.sh 直接跑
    pytest 时临时文件仍落到 C 盘（本机实测过，见 docs/m0-remediation.md §7.7）。
    """
    import tempfile

    cached = Path(os.path.abspath(tempfile.gettempdir()))
    assert PROJECT_ROOT in cached.parents, f"tempfile 缓存目录在项目外: {cached}"

    with tempfile.NamedTemporaryFile(prefix="env-isolation-", delete=False) as fh:
        fh.write(b"probe")
        created = Path(fh.name)
    try:
        resolved = Path(os.path.abspath(created))
        assert PROJECT_ROOT in resolved.parents, f"临时文件落到项目外: {resolved}"
    finally:
        created.unlink(missing_ok=True)


def test_uv_cache_dir_resolves_inside_project() -> None:
    """uv 自己的缓存目录也必须在项目内（uv 是依赖安装的主要写入方）。"""
    uv = shutil.which("uv")
    if not uv:
        # 门禁下会被 conftest 判为 FAIL（HALCON_MCP_STRICT_SKIPS=1）。
        pytest.skip("需要 uv；运行 bash scripts/check_deps.sh 查看诊断")
    script = (
        f'source "{ENV_SCRIPT.as_posix()}" >/dev/null 2>&1; uv cache dir'
    )
    proc = subprocess.run(
        [_bash(), "-c", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )
    reported = Path(os.path.abspath(proc.stdout.strip().splitlines()[-1]))
    assert PROJECT_ROOT in reported.parents, f"uv 缓存不在项目内: {reported}"


def test_pyinstaller_outputs_are_declared_project_local() -> None:
    """构建脚本必须显式指定 work/dist/spec 路径，不能落到默认位置。"""
    text = (PROJECT_ROOT / "docs" / "m0-report.md").read_text(encoding="utf-8")
    assert "build/pyinstaller" in text
    for flag in ("--distpath", "--workpath", "--specpath"):
        assert flag in text, f"报告未记录 {flag} 的使用"
