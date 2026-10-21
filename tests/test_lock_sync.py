"""锁文件同步回归测试（M0 整改 P1）。

断言的是**真实命令行为**，不是文本存在性：
- 正向：`uv lock --check` 通过，且 `.venv` 与 `uv.lock` + `[dev]` extra 完全同步；
- 负向：依赖声明漂移、项目版本漂移、锁文件缺失/损坏时，`--locked` 必须失败；
- 结构：`scripts/bootstrap.sh` 必须走 `uv sync --locked`，不得退回 `uv pip install`。

所有副本只落在项目 `tmp/` 下，测试结束删除；全程 `--offline`，不访问网络。
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BOOTSTRAP = PROJECT_ROOT / "scripts" / "bootstrap.sh"
UV_CACHE = PROJECT_ROOT / ".cache" / "uv"


def _uv_env() -> dict[str, str]:
    """把 uv 的缓存与临时目录钉在项目内（不允许落 C 盘）。"""
    env = dict(os.environ)
    env["UV_CACHE_DIR"] = str(UV_CACHE)
    env["TEMP"] = str(PROJECT_ROOT / "tmp")
    env["TMP"] = str(PROJECT_ROOT / "tmp")
    env.setdefault("UV_PYTHON_DOWNLOADS", "never")  # 测试不得下载解释器
    return env


def _run_uv(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["uv", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",  # 本机控制台默认 GBK，uv 会输出 UTF-8 字符
        check=False,
        env=_uv_env(),
        timeout=120,
    )


@pytest.fixture(scope="module", autouse=True)
def _require_uv() -> None:
    """本模块是 G0 锁约束的核心证据，缺 uv 时无法验证。

    直接跑 pytest 时 skip（允许开发者在没装 uv 的机器上跑其它用例）；
    门禁 `scripts/check.sh` 会置 `HALCON_MCP_STRICT_SKIPS=1`，由 conftest 把
    这里的 skip 判为 FAIL，并先行执行 `scripts/check_deps.sh` 给出安装诊断。
    """
    if shutil.which("uv") is None:
        pytest.skip("需要 uv（https://docs.astral.sh/uv/）；运行 bash scripts/check_deps.sh 查看诊断")


def test_lockfile_is_up_to_date_with_pyproject() -> None:
    proc = _run_uv(["lock", "--check", "--offline"], PROJECT_ROOT)
    assert proc.returncode == 0, f"uv.lock 与 pyproject.toml 不一致:\n{proc.stderr}"


def test_venv_is_synchronized_with_lockfile_and_dev_extra() -> None:
    proc = _run_uv(
        ["sync", "--locked", "--extra", "dev", "--check", "--offline"],
        PROJECT_ROOT,
    )
    assert proc.returncode == 0, f".venv 与锁定依赖不同步:\n{proc.stdout}\n{proc.stderr}"
    # uv 在 Windows 上把进度信息写 stderr，两路都要看。
    combined = proc.stdout + proc.stderr
    assert "Would make no changes" in combined, combined


def _copy_project_metadata(dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    for name in ("pyproject.toml", "uv.lock", "README.md"):
        shutil.copy2(PROJECT_ROOT / name, dest / name)
    # hatchling 需要 src 包目录存在才能构建出 editable 元数据。
    shutil.copytree(PROJECT_ROOT / "src" / "halcon_mcp", dest / "src" / "halcon_mcp")


def test_negative_dependency_drift_is_detected(workdir: Path) -> None:
    copy = workdir / "drift"
    _copy_project_metadata(copy)
    pyproject = copy / "pyproject.toml"
    original = pyproject.read_text(encoding="utf-8")
    assert 'ruff==0.14.5' in original
    pyproject.write_text(original.replace('ruff==0.14.5', 'ruff==0.14.4'), encoding="utf-8")

    proc = _run_uv(["lock", "--check", "--offline"], copy)
    assert proc.returncode != 0, "依赖声明改动后 --check 必须失败"
    proc_sync = _run_uv(["sync", "--locked", "--extra", "dev", "--dry-run", "--offline"], copy)
    assert proc_sync.returncode != 0, "--locked 不允许重新求解"


def test_negative_version_drift_is_detected(workdir: Path) -> None:
    copy = workdir / "version-drift"
    _copy_project_metadata(copy)
    pyproject = copy / "pyproject.toml"
    original = pyproject.read_text(encoding="utf-8")
    pyproject.write_text(
        original.replace('version = "0.1.0"', 'version = "0.1.1"', 1), encoding="utf-8"
    )
    proc = _run_uv(["lock", "--check", "--offline"], copy)
    assert proc.returncode != 0, "项目版本漂移必须被 --check 发现"


def test_negative_missing_lockfile_fails_locked_sync(workdir: Path) -> None:
    copy = workdir / "no-lock"
    _copy_project_metadata(copy)
    (copy / "uv.lock").unlink()
    proc = _run_uv(["sync", "--locked", "--extra", "dev", "--dry-run", "--offline"], copy)
    assert proc.returncode != 0
    assert "lockfile" in (proc.stdout + proc.stderr).lower()


def test_negative_corrupted_lockfile_is_rejected(workdir: Path) -> None:
    copy = workdir / "corrupt"
    _copy_project_metadata(copy)
    lock = copy / "uv.lock"
    lock.write_text("version = 1\nthis is not a lockfile\n", encoding="utf-8")
    proc = _run_uv(["sync", "--locked", "--extra", "dev", "--dry-run", "--offline"], copy)
    assert proc.returncode != 0, "损坏的 uv.lock 不得被接受"


def test_bootstrap_uses_locked_sync() -> None:
    # 只看可执行语句，注释中允许提及被替换掉的旧命令。
    commands = [
        line.strip()
        for line in BOOTSTRAP.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    body = "\n".join(commands)
    assert any(line.startswith("uv sync --locked") for line in commands), (
        "bootstrap.sh 必须使用 uv sync --locked"
    )
    assert "--extra dev" in body, "bootstrap.sh 必须安装 dev 额外依赖"
    assert "uv pip install" not in body, "bootstrap.sh 不得退回不校验锁文件的 uv pip install"
    assert "pyinstaller" not in body.lower(), "PyInstaller 只做 M0 独立试验，不进产品依赖"
