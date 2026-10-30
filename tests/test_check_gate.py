"""依赖门禁回归：缺 uv 时自检必须失败，uv 可用时必须完整通过。

背景（M0 第二轮独立复验 P2）：本机 `uv` 不在 PATH 时，`tests/test_lock_sync.py`
7 项 + `tests/test_env_isolation.py` 1 项全部 skip，pytest 退出码仍为 0，
`check.sh` 照样打印 `ALL CHECKS PASSED` —— 依赖锁定这条核心证据在最不利环境下
完全没有被验证，却报绿灯。

本文件守住四件事：
1. `scripts/check_deps.sh` 在 uv 不可用时非 0 退出并给出可操作诊断；
2. `scripts/check.sh` 端到端在 uv 不可用时非 0，且 ruff/mypy 仍能独立跑通
   （证明失败可归因于 uv，而不是环境整体崩掉）；
3. uv 已安装但不在 PATH 时，env.sh 能只读发现它，门禁照常通过；
4. uv 可用时关键用例真实执行、不出现 skip。
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CHECK_SH = PROJECT_ROOT / "scripts" / "check.sh"
CHECK_DEPS_SH = PROJECT_ROOT / "scripts" / "check_deps.sh"
PYTHON = PROJECT_ROOT / ".venv" / "Scripts" / "python.exe"

# 本文件里「端到端跑一遍 check.sh」的用例，耗时等于内层整套 pytest 的时长，
# 会随套件规模线性增长（#31 加入 918 条策编数据的真实索引回归后，本机从
# 约 117s 增到约 143s），因此不能再套用全局 --timeout=120。这里给它单独
# 放宽到 600s：仍能拦住真正的死锁，但不会因为套件变大而误杀。
END_TO_END_TIMEOUT = 600

# 本文件会端到端调用 check.sh，而 check.sh 又会跑 pytest。嵌套运行由
# tests/conftest.py 按 HALCON_MCP_GATE_INNER 在收集阶段剔除本文件，这里只需
# 在调用时置位该标记以截断递归。
NESTED_ENV = "HALCON_MCP_GATE_INNER"

UV_CANDIDATES = (
    "~/.local/bin/uv.exe",
    "~/.local/bin/uv",
    "~/.cargo/bin/uv.exe",
    "~/.cargo/bin/uv",
)


def _find_uv() -> str | None:
    """按 env.sh 同样的顺序找 uv（PATH → HALCON_MCP_UV → 标准用户级安装位置）。"""
    found = shutil.which("uv")
    if found:
        return found
    explicit = os.environ.get("HALCON_MCP_UV")
    if explicit and Path(explicit).is_file():
        return explicit
    for pattern in UV_CANDIDATES:
        candidate = Path(pattern).expanduser()
        if candidate.is_file():
            return str(candidate)
    return None


def _bash() -> str:
    return shutil.which("bash") or ""


def _env_without_uv(**overrides: str) -> dict[str, str]:
    """构造「uv 不可用」的环境：PATH 移除 uv 目录 + 关闭标准位置探测。

    这样即使本机装了 uv 也能真实复现「没装 uv 的机器」上的门禁行为。
    """
    env = dict(os.environ)
    uv = _find_uv()
    if uv:
        uv_dir = os.path.normcase(os.path.dirname(os.path.abspath(uv)))
        env["PATH"] = os.pathsep.join(
            p
            for p in os.environ.get("PATH", "").split(os.pathsep)
            if p and os.path.normcase(os.path.abspath(p)) != uv_dir
        )
    env.pop("HALCON_MCP_UV", None)
    env["HALCON_MCP_UV_DISCOVERY"] = "off"
    env[NESTED_ENV] = "1"  # 截断 check.sh → pytest → check.sh 的递归
    env.pop("HALCON_MCP_STRICT_SKIPS", None)
    env.update(overrides)
    return env


def _run(
    args: list[str], env: dict[str, str], timeout: int = 300
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        env=env,
        timeout=timeout,
    )


def test_uv_must_be_installed_for_g0() -> None:
    """前提：M0 的依赖锁定门禁必须在有 uv 的机器上验证。

    本机找不到 uv 时不是「跳过」，而是明确失败——这正是要防止的静默绿灯。
    """
    uv = _find_uv()
    assert uv is not None, (
        "未找到 uv：uv.lock 一致性门禁无法验证。"
        "请按 scripts/check_deps.sh 的诊断安装 uv（M0 基线 0.11.3）。"
    )
    assert Path(uv).is_file()


def test_dependency_gate_fails_loudly_without_uv() -> None:
    proc = _run([_bash(), str(CHECK_DEPS_SH)], _env_without_uv())
    combined = proc.stdout + proc.stderr
    assert proc.returncode != 0, f"缺 uv 时依赖门禁必须失败:\n{combined}"
    assert "DEPENDENCY GATE FAILED" in combined
    assert "未找到 uv" in combined
    # 诊断必须可操作：说清楚为什么失败、怎么修，而不是只说 rc!=0。
    assert "uv --version" in combined
    assert "PATH" in combined
    assert "https://docs.astral.sh/uv/" in combined


def test_dependency_gate_passes_when_uv_available() -> None:
    proc = _run([_bash(), str(CHECK_DEPS_SH)], dict(os.environ))
    combined = proc.stdout + proc.stderr
    assert proc.returncode == 0, combined
    assert "DEPENDENCY GATE PASSED" in combined
    assert "uv lock --check --offline" in combined
    assert "uv sync --locked --extra dev --check --offline" in combined


def test_installed_but_missing_from_path_is_discovered() -> None:
    """uv 已安装但不在 PATH（不同 Agent 运行器 PATH 不一致）时不得误判为缺失。"""
    uv = _find_uv()
    assert uv is not None, "需要本机已安装 uv"
    # HALCON_MCP_UV 允许写成 Windows 路径（不同运行器传参习惯不同），env.sh 会转换。
    env = _env_without_uv(HALCON_MCP_UV=uv)
    env["HALCON_MCP_UV_DISCOVERY"] = "on"
    proc = _run([_bash(), str(CHECK_DEPS_SH)], env)
    combined = proc.stdout + proc.stderr
    assert proc.returncode == 0, f"应通过 HALCON_MCP_UV 发现 uv:\n{combined}"
    assert "DEPENDENCY GATE PASSED" in combined


def test_strict_mode_turns_critical_skips_into_failure() -> None:
    """同一批用例：默认模式 skip→rc0（旧漏洞），严格模式 skip→rc≠0。"""
    loose = _run(
        [str(PYTHON), "-m", "pytest", "tests/test_lock_sync.py", "-q", "-p", "no:cacheprovider"],
        _env_without_uv(),
    )
    assert loose.returncode == 0, f"缺少 uv 时非严格模式确实会 skip 并返回 0（旧漏洞）:\n{loose.stdout}"
    assert "skipped" in loose.stdout

    strict = _run(
        [str(PYTHON), "-m", "pytest", "tests/test_lock_sync.py", "-q", "-p", "no:cacheprovider"],
        _env_without_uv(HALCON_MCP_STRICT_SKIPS="1"),
    )
    assert strict.returncode != 0, "严格模式下关键用例 skip 必须判失败"
    assert "HALCON_MCP_STRICT_SKIPS" in strict.stdout


@pytest.mark.timeout(END_TO_END_TIMEOUT)
def test_check_sh_end_to_end_fails_without_uv_and_still_runs_static_checks() -> None:
    # 这里必须显式传 timeout：``_run`` 的默认值是 300s，而 check.sh 内部还要再跑
    # 一遍整套 pytest（本机实测 223s），加上 deps/ruff/mypy/probe/cli 已经越过 300s。
    # 只放宽 pytest 标记不够——subprocess 会先抛 TimeoutExpired，用例照样红。
    proc = _run([_bash(), str(CHECK_SH)], _env_without_uv(), timeout=END_TO_END_TIMEOUT)
    output = proc.stdout + proc.stderr
    assert proc.returncode != 0, f"缺 uv 时 check.sh 不得返回 0:\n{output}"
    assert "CHECKS FAILED" in output
    assert "ALL CHECKS PASSED" not in output
    assert "[FAIL] deps" in output
    assert "[FAIL] pytest" in output
    # ruff/mypy 仍应各自通过：失败必须可归因到 uv，而不是误伤静态检查。
    assert "[PASS] ruff" in output
    assert "[PASS] mypy" in output


def test_critical_suites_run_without_skip_when_uv_available() -> None:
    """uv 可用时，两条关键证据链必须真实执行：0 skipped、0 failed。"""
    env = dict(os.environ)
    env[NESTED_ENV] = "1"
    env["HALCON_MCP_STRICT_SKIPS"] = "1"
    proc = _run(
        [
            str(PYTHON),
            "-m",
            "pytest",
            "tests/test_lock_sync.py",
            "tests/test_env_isolation.py",
            "-q",
            "-rs",
        ],
        env,
    )
    output = proc.stdout + proc.stderr
    assert proc.returncode == 0, output
    assert "skipped" not in output, f"uv 可用时关键用例不得被跳过:\n{output}"
    # 不写死条数：两文件用例数会随整改增长，这里要求「全部通过且无 skip」。
    assert " passed" in output and "failed" not in output, output


def test_check_sh_uses_strict_skip_mode() -> None:
    """防止有人把严格模式或依赖门禁从 check.sh 里删掉（回归到此漏洞）。"""
    commands = [
        line.strip()
        for line in CHECK_SH.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    body = "\n".join(commands)
    assert "HALCON_MCP_STRICT_SKIPS=1" in body, "check.sh 必须开启严格 skip 模式"
    assert "check_deps.sh" in body, "check.sh 必须调用依赖门禁脚本"
