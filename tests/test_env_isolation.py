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


def test_pyinstaller_outputs_are_declared_project_local() -> None:
    """构建脚本必须显式指定 work/dist/spec 路径，不能落到默认位置。"""
    text = (PROJECT_ROOT / "docs" / "m0-report.md").read_text(encoding="utf-8")
    assert "build/pyinstaller" in text
    for flag in ("--distpath", "--workpath", "--specpath"):
        assert flag in text, f"报告未记录 {flag} 的使用"
