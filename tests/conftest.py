"""pytest 全局配置：所有临时产物必须落在项目目录内，且并发会话互不干扰。"""

from __future__ import annotations

import atexit
import os
import shutil
import tempfile
import uuid
from collections.abc import Generator
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TMP_ROOT = PROJECT_ROOT / "tmp" / "pytest"
BASETEMP_ROOT = PROJECT_ROOT / ".cache" / "pytest-basetemp"

# 门禁严格模式：由 scripts/check.sh 设置。这些文件断言的是 M0 的依赖锁定与环境
# 隔离，skip 等价于「根本没验证」，不允许被计为通过。
STRICT_SKIP_ENV = "HALCON_MCP_STRICT_SKIPS"
CRITICAL_TEST_MODULES = ("test_lock_sync.py", "test_env_isolation.py")
# 按 nodeid 精确指定的关键用例：即使位于非关键模块，skip 也必须判失败。
# `test_absent_subtree_is_created_for_explicit_target` 曾因子树有残留而 skip，
# 使「首次无子树」这条证据凭空消失且门禁仍绿（第三轮复验 §5.3）。
CRITICAL_TESTS = ("test_absent_subtree_is_created_for_explicit_target",)

# 门禁内部标记：tests/test_check_gate.py 会端到端调用 check.sh，而 check.sh 又会
# 调用 pytest。置位后把门禁自测从这一层收集中剔除（deselect，不是 skip），
# 既避免无限递归，也不在门禁输出里制造「看起来像被跳过」的假象。
GATE_INNER_ENV = "HALCON_MCP_GATE_INNER"
GATE_SELF_TEST_MODULE = "test_check_gate.py"

# 本会话专属目录：PID + uuid，保证两个并发 pytest 进程各用各的根，不互删。
# 旧实现把 `--basetemp` 固定成 `.cache/pytest-basetemp`，pytest 在每个会话开始
# 时 `rm_rf(basetemp)`，于是并发进程会删除对方的 tmp_path（独立验收已复现
# 1 failed + 1 error）。固定路径换成了这里的会话唯一路径。
_SESSION_TAG = f"{os.getpid()}-{uuid.uuid4().hex[:8]}"
SESSION_TMP = TMP_ROOT / f"session-{_SESSION_TAG}"
SESSION_BASETEMP = BASETEMP_ROOT / f"run-{_SESSION_TAG}"


def _prune_session_dirs() -> None:
    """会话结束尽力删除自己的临时根；删除失败留在原处（不抛出）。"""
    for path in (SESSION_TMP, SESSION_BASETEMP):
        shutil.rmtree(path, ignore_errors=True)


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config: pytest.Config) -> None:
    SESSION_TMP.mkdir(parents=True, exist_ok=True)
    for var in ("TEMP", "TMP", "TMPDIR"):
        os.environ[var] = str(SESSION_TMP)
    # tempfile 在首次调用 gettempdir() 时就把结果缓存进 tempfile.tempdir；
    # pytest 处理 basetemp 时可能早于本 hook 调用过它。只改环境变量不足以
    # 生效，必须同时覆盖缓存值，否则未 source scripts/env.sh 直接跑 pytest 时
    # 临时文件仍会落到 C 盘。
    tempfile.tempdir = str(SESSION_TMP)
    os.environ["PYTHONPYCACHEPREFIX"] = str(PROJECT_ROOT / ".cache" / "pycache")

    # 会话唯一 basetemp：显式覆盖 `--basetemp`（含命令行/pyproject 传入的值）。
    # 必须 tryfirst：_pytest.tmpdir 的 pytest_configure 会立刻用
    # config.option.basetemp 构造 TempPathFactory 并缓存，晚于它的修改不生效。
    config.option.basetemp = str(SESSION_BASETEMP)
    atexit.register(_prune_session_dirs)


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if os.environ.get(GATE_INNER_ENV) != "1":
        return
    kept = [item for item in items if Path(str(item.path)).name != GATE_SELF_TEST_MODULE]
    dropped = len(items) - len(kept)
    if dropped:
        items[:] = kept
        print(f"[gate] 门禁内部运行：已剔除 {dropped} 项门禁自测（防递归）")


def _strict_skips_enabled() -> bool:
    return os.environ.get(STRICT_SKIP_ENV) == "1"


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(
    item: pytest.Item, call: pytest.CallInfo[object]
) -> Generator[None, None, None]:
    """严格模式下把关键模块的 skip 判为 FAIL。

    缺 uv / 缺 bash 时相关用例会 skip，而 pytest 对 skip 返回 0；门禁必须区分
    「验证通过」与「根本没验证」，因此 scripts/check.sh 会开启本模式。
    """
    outcome = yield
    report = outcome.get_result()
    if not _strict_skips_enabled() or not report.skipped:
        return
    critical = Path(str(item.path)).name in CRITICAL_TEST_MODULES or any(
        name in item.nodeid for name in CRITICAL_TESTS
    )
    if not critical:
        return
    reason = str(report.longrepr[2]) if isinstance(report.longrepr, tuple) else "skipped"
    report.outcome = "failed"
    report.longrepr = (
        f"{item.nodeid}: 关键用例被跳过，门禁严格模式（{STRICT_SKIP_ENV}=1）判为失败。\n"
        f"skip 原因：{reason}"
    )


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    """`HALCON_MCP_PRINT_TMP_ROOTS=1` 时打印本会话的临时根，供并发回归核对。

    并发回归需要证明「两个同时运行的 pytest 进程使用互不相同的 basetemp」，
    而 basetemp 只存在于进程内，因此提供一个只读的观测出口。
    """
    if os.environ.get("HALCON_MCP_PRINT_TMP_ROOTS") != "1":
        return
    # 项目路径含空格，不能塞进 `key=value` 形式；每个根单独一行。
    print(f"\n[session-roots] pid={os.getpid()}")
    print(f"[session-tmp] {SESSION_TMP}")
    print(f"[session-basetemp] {SESSION_BASETEMP}")


@pytest.fixture(scope="session", autouse=True)
def isolate_probe_root() -> Generator[Path, None, None]:
    """把探针的安全边界根重定向到本会话专属沙箱（仅在 pytest 进程内）。

    探针唯一可写子树是 `<根>/tmp/m0-probe`。若所有 pytest 会话都用真实项目根，
    两个并发进程会争抢同一个 `tmp/m0-probe`（一个在重命名/替换 junction 时，
    另一个就会失败）。会话根换成 `SESSION_TMP/probe-sandbox` 后，并发互不影响，
    仍然完整落在 `D:\\Halcon MCP` 内。

    注意：只改测试进程内的模块常量；CLI（`python -m halcon_mcp.security.probe`、
    `scripts/check.sh` 的 acl-probe）走独立进程，安全边界仍是真实项目根。
    """
    from halcon_mcp.security import probe as probe_module

    original = probe_module._PROJECT_ROOT
    sandbox = SESSION_TMP / "probe-sandbox"
    sandbox.mkdir(parents=True, exist_ok=True)
    probe_module._PROJECT_ROOT = sandbox
    try:
        yield sandbox
    finally:
        probe_module._PROJECT_ROOT = original


@pytest.fixture()
def workdir(tmp_path: Path) -> Path:
    """确保测试临时目录位于项目 tmp/ 下，而不是系统临时目录。"""
    assert PROJECT_ROOT in tmp_path.parents or tmp_path == SESSION_TMP
    return tmp_path


@pytest.fixture(scope="session")
def session_basetemp() -> Path:
    """本会话 basetemp 的绝对路径（并发回归用来断言两个进程的根不同）。"""
    return SESSION_BASETEMP
