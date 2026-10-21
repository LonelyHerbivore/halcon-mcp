"""pytest 临时目录的并发隔离回归（M0 第四轮 P2）。

第三轮独立验收实测：`pyproject.toml` 里固定的 `--basetemp=.cache/pytest-basetemp`
会让两个并发 pytest 会话在启动时互相 `rm_rf` 对方的 tmp_path，复现为
`1 failed + 1 error`（其中一个报 `FileExistsError: ...pytest-basetemp`）。
本文件守住三件事：

1. **结构**：`pyproject.toml` 不得再写死 `--basetemp`；会话根必须是 PID+uuid 唯一；
2. **机制负例**：pytest 对给定 basetemp 会在会话开始时清空 —— 固定路径必然互删；
3. **真实并发正例**：两个独立 pytest 进程同时跑同一批正/负例，各自使用不同
   临时根、都返回 0、且都不出现互删类错误。
"""

from __future__ import annotations

import os
import subprocess
import tomllib
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
PYPROJECT = PROJECT_ROOT / "pyproject.toml"
PYTHON = PROJECT_ROOT / ".venv" / "Scripts" / "python.exe"
CONFTEST = PROJECT_ROOT / "tests" / "conftest.py"

# 并发用例真正执行的测试文件：既有正例（锁与 venv 同步）也有负例（漂移必失败），
# 并且都使用 `workdir`（= tmp_path），正是会被互删波及的那类用例；
# 再加上探针路径安全（会争抢 `tmp/m0-probe` 与 junction 名称）与 SQLite/ACL，
# 覆盖第三轮复验里两类真实的并发冲突。
CONCURRENT_TARGETS = (
    "tests/test_lock_sync.py",
    "tests/test_probe_path_safety.py",
    "tests/test_sqlite_fts5.py",
)
CONCURRENT_TIMEOUT = 240


def _env(**overrides: str) -> dict[str, str]:
    env = dict(os.environ)
    env["HALCON_MCP_GATE_INNER"] = "1"  # 截断「pytest → check.sh → pytest」递归
    env["HALCON_MCP_PRINT_TMP_ROOTS"] = "1"
    env.update(overrides)
    return env


def _parse_roots(output: str) -> tuple[Path, Path] | None:
    tmp: Path | None = None
    basetemp: Path | None = None
    for line in output.splitlines():
        stripped = line.strip()
        if stripped.startswith("[session-tmp] "):
            tmp = Path(stripped.removeprefix("[session-tmp] "))
        elif stripped.startswith("[session-basetemp] "):
            basetemp = Path(stripped.removeprefix("[session-basetemp] "))
    if tmp is None or basetemp is None:
        return None
    return tmp, basetemp


def test_pyproject_has_no_fixed_basetemp() -> None:
    """写死 --basetemp 就是并发互删的根因，必须留在配置层之外。"""
    addopts = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["tool"]["pytest"][
        "ini_options"
    ]["addopts"]
    assert "--basetemp" not in addopts, f"addopts 不得固定 basetemp: {addopts}"


def test_session_roots_are_unique_and_inside_project() -> None:
    """会话根必须带 PID+uuid，且落在项目内（不允许 C 盘）。"""
    source = CONFTEST.read_text(encoding="utf-8")
    assert "_SESSION_TAG" in source and "os.getpid()" in source
    assert "uuid.uuid4()" in source

    proc = subprocess.run(
        [str(PYTHON), "-m", "pytest", "--collect-only", "-q", "tests/test_env_isolation.py"],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        env=_env(),
        timeout=CONCURRENT_TIMEOUT,
    )
    roots = _parse_roots(proc.stdout)
    assert roots is not None, f"未拿到会话根:\n{proc.stdout}\n{proc.stderr}"
    tmp_root, basetemp = roots
    for path in (tmp_root, basetemp):
        assert PROJECT_ROOT in path.parents, f"临时根跑到项目外: {path}"
    # 子进程根目录里带的是子进程 PID，不会是当前进程的 PID（否则会复用同一根）。
    assert f"-{os.getpid()}-" not in str(basetemp), "子进程复用了父进程的会话根"


def test_fixed_basetemp_is_wiped_at_session_start(tmp_path: Path) -> None:
    """机制负例：给定 basetemp 时 pytest 在会话开始时清空该目录。

    这就是「两个并发会话用同一 basetemp 必然互删」的确定性证据。
    本次故意在项目的 `tests/` 之外（tmp_path）建一个最小测试与最小 conftest，
    避免使用项目 conftest 的会话唯一化逻辑。
    """
    sandbox = tmp_path / "sandbox"
    sandbox.mkdir()
    (sandbox / "conftest.py").write_text("", encoding="utf-8")
    # 必须真的用到 tmp_path：pytest 是懒创建 basetemp 的，不用就永远不会
    # 触发 `rm_rf(basetemp)`，负例反而会「通过」而失去说服力。
    (sandbox / "test_trivial.py").write_text(
        "def test_ok(tmp_path):\n    assert tmp_path.is_dir()\n", encoding="utf-8"
    )
    basetemp = sandbox / "fixed-basetemp"
    basetemp.mkdir()
    victim = basetemp / "left-by-previous-session.txt"
    victim.write_text("would be deleted by a concurrent session", encoding="utf-8")

    proc = subprocess.run(
        [str(PYTHON), "-m", "pytest", "-q", "--basetemp", str(basetemp), "test_trivial.py"],
        cwd=str(sandbox),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        env=_env(),
        timeout=CONCURRENT_TIMEOUT,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert not victim.exists(), "固定 basetemp 未被清空（与 pytest 行为不符）"


def test_concurrent_sessions_do_not_delete_each_other(tmp_path: Path) -> None:
    """真实并发正例：两个独立 pytest 进程同时跑同一批正/负例，都通过。

    第三轮复验的复现方式即「同时启动两个 pytest 跑 test_lock_sync.py」；
    固定 basetemp 时会出现 1 failed + 1 error，改为会话唯一后必须两边全过，
    且两个进程报告的 basetemp 互不相同。

    这里同时跑锁同步（正/负例）、探针路径安全（会争抢子树与 junction 名）
    与 SQLite（文件句柄）三组，覆盖两类真实的并发冲突。
    """
    procs = [
        subprocess.Popen(
            [str(PYTHON), "-m", "pytest", *CONCURRENT_TARGETS, "-q"],
            cwd=str(PROJECT_ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=_env(),
        )
        for _ in range(2)
    ]
    outputs = [p.communicate(timeout=CONCURRENT_TIMEOUT)[0] for p in procs]
    codes = [p.returncode for p in procs]

    for index, (code, output) in enumerate(zip(codes, outputs, strict=True)):
        assert code == 0, f"并发进程 {index} 失败（rc={code}）:\n{output}"
        assert " passed" in output
        assert "failed" not in output, f"并发进程 {index} 出现失败:\n{output}"
        assert "FileExistsError" not in output, f"并发进程 {index} 互删临时根:\n{output}"
        assert "FileNotFoundError" not in output, f"并发进程 {index} 互删临时根:\n{output}"
        # 探针子系统失败会以 ProbePathError/PermissionError 出现，必须显式排除。
        assert "ProbePathError" not in output, f"并发进程 {index} 争抢探针子树:\n{output}"

    roots = [_parse_roots(output) for output in outputs]
    assert all(root is not None for root in roots), outputs
    basetemps = {str(root[1]) for root in roots if root is not None}
    assert len(basetemps) == 2, f"两个并发会话使用了相同的 basetemp: {basetemps}"
    tmps = {str(root[0]) for root in roots if root is not None}
    assert len(tmps) == 2, f"两个并发会话使用了相同的临时根: {tmps}"


def test_running_from_other_cwd_keeps_roots_in_project(tmp_path: Path) -> None:
    """从别的工作目录调用也无法把临时根带出项目（rootdir 固定为项目根）。"""
    proc = subprocess.run(
        [
            str(PYTHON),
            "-m",
            "pytest",
            str(PROJECT_ROOT / "tests" / "test_env_isolation.py"),
            "--collect-only",
            "-q",
        ],
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        env=_env(),
        timeout=CONCURRENT_TIMEOUT,
    )
    roots = _parse_roots(proc.stdout)
    assert roots is not None, proc.stdout + proc.stderr
    assert PROJECT_ROOT in roots[0].parents
    assert PROJECT_ROOT in roots[1].parents
