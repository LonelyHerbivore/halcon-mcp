"""Ticket #8 e2e 生成器的纯测试（不启动服务、HALCON 或 sleeper）。

``scripts/e2e_ticket08_cancellation.py`` 里有两段嵌套模板：bootstrap 与 Worker
包装器。外层脚本本身语法正确，不代表 ``%`` 插值能跑通——残留的裸 ``%d`` 会在
生成时直接 ``TypeError``。这里只做生成 + ``compile`` + 文本断言。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
E2E_SCRIPT = PROJECT_ROOT / "scripts" / "e2e_ticket08_cancellation.py"


def _load_e2e() -> object:
    spec = importlib.util.spec_from_file_location("ticket08_e2e", E2E_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["ticket08_e2e"] = module
    spec.loader.exec_module(module)
    return module


def test_sleeper_wrapper_source_generates_and_compiles(tmp_path: Path) -> None:
    e2e = _load_e2e()
    wrapper = e2e._write_sleeper_wrapper(  # type: ignore[attr-defined]
        tmp_path,
        real_module="halcon_mcp.runtime.worker",
        pid_file=tmp_path / "sleeper.pid",
        report_file=tmp_path / "worker-tree.json",
    )
    source = wrapper.read_text(encoding="utf-8")
    compile(source, str(wrapper), "exec")
    # 模块选择、身份实采与原始模块重入都必须真的写进生成物。
    assert 'runpy.run_module("halcon_mcp.runtime.worker"' in source
    assert "_query_parent(sleeper.pid)" in source
    # 生成物里应只剩运行期一次插值：模板占位符必须全部被替换掉。
    assert "%(" not in source, "模板占位符未被替换"
    assert str(tmp_path / "sleeper.pid") in source
    assert str(tmp_path / "worker-tree.json") in source


def test_server_bootstrap_source_generates_and_compiles(tmp_path: Path) -> None:
    e2e = _load_e2e()
    ready, go, log = tmp_path / "ready", tmp_path / "go", tmp_path / "sync.log"
    bootstrap = e2e._write_server_bootstrap(  # type: ignore[attr-defined]
        tmp_path,
        ready_file=ready,
        go_file=go,
        log_file=log,
        sync_tool="sweep_candidate",
        sync_index=1,
    )
    source = bootstrap.read_text(encoding="utf-8")
    compile(source, str(bootstrap), "exec")
    # 同步事件齐全：ready → 观察同一 cancel_event → 放行。
    assert '"event": "candidate_enter"' in source
    assert '"event": "candidate_ready"' in source
    assert '"event": "cancel_observed"' in source
    assert '"event": "released"' in source
    # Worker 模块运行时覆盖接入。
    assert "TICKET08_WORKER_MODULE" in source
    assert "controller_mod.WORKER_MODULE = worker_module" in source
    assert "SYNC_CANDIDATE_INDEX = 1" in source
    assert str(ready) in source and str(go) in source and str(log) in source


def test_bootstrap_reads_injection_points() -> None:
    e2e = _load_e2e()
    assert e2e.SERVER_BOOTSTRAP_MODULE == "ticket08_sync_server"  # type: ignore[attr-defined]
    assert e2e.SLEEPER_WRAPPER_MODULE == "ticket08_sleeper_wrapper"  # type: ignore[attr-defined]
