"""pytest 全局配置：所有临时产物必须落在项目目录内。"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Generator
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TMP_ROOT = PROJECT_ROOT / "tmp" / "pytest"

# 门禁严格模式：由 scripts/check.sh 设置。这些文件断言的是 M0 的依赖锁定与环境
# 隔离，skip 等价于「根本没验证」，不允许被计为通过。
STRICT_SKIP_ENV = "HALCON_MCP_STRICT_SKIPS"
CRITICAL_TEST_MODULES = ("test_lock_sync.py", "test_env_isolation.py")

# 门禁内部标记：tests/test_check_gate.py 会端到端调用 check.sh，而 check.sh 又会
# 调用 pytest。置位后把门禁自测从这一层收集中剔除（deselect，不是 skip），
# 既避免无限递归，也不在门禁输出里制造「看起来像被跳过」的假象。
GATE_INNER_ENV = "HALCON_MCP_GATE_INNER"
GATE_SELF_TEST_MODULE = "test_check_gate.py"


def pytest_configure(config: pytest.Config) -> None:
    TMP_ROOT.mkdir(parents=True, exist_ok=True)
    for var in ("TEMP", "TMP"):
        os.environ[var] = str(TMP_ROOT)
    # tempfile 在首次调用 gettempdir() 时就把结果缓存进 tempfile.tempdir；
    # pytest 处理 --basetemp 时可能早于本 hook 调用过它。只改环境变量不足以
    # 生效，必须同时覆盖缓存值，否则未 source scripts/env.sh 直接跑 pytest 时
    # 临时文件仍会落到 C 盘。
    tempfile.tempdir = str(TMP_ROOT)
    os.environ["PYTHONPYCACHEPREFIX"] = str(PROJECT_ROOT / ".cache" / "pycache")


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
    if Path(str(item.path)).name not in CRITICAL_TEST_MODULES:
        return
    reason = str(report.longrepr[2]) if isinstance(report.longrepr, tuple) else "skipped"
    report.outcome = "failed"
    report.longrepr = (
        f"{item.nodeid}: 关键用例被跳过，门禁严格模式（{STRICT_SKIP_ENV}=1）判为失败。\n"
        f"skip 原因：{reason}"
    )


@pytest.fixture()
def workdir(tmp_path: Path) -> Path:
    """确保测试临时目录位于项目 tmp/ 下，而不是系统临时目录。"""
    assert PROJECT_ROOT in tmp_path.parents or tmp_path == TMP_ROOT
    return tmp_path
