"""Ticket #8 e2e 生成器的纯测试（不启动服务、HALCON 或 sleeper）。

``scripts/e2e_ticket08_cancellation.py`` 里有两段嵌套模板：bootstrap 与 Worker
包装器。外层脚本本身语法正确，不代表 ``%`` 插值能跑通——残留的裸 ``%d`` 会在
生成时直接 ``TypeError``。这里只做生成 + ``compile`` + 文本断言。
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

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
    # 同次采样还要记 wrapper 自己的父 PID，用来核对 ownership→wrapper→sleeper 链。
    assert '"worker_parent_pid_observed": _query_parent(worker_pid)' in source
    # 生成物里应只剩运行期一次插值：模板占位符必须全部被替换掉。
    assert "%(" not in source, "模板占位符未被替换"
    assert str(tmp_path / "sleeper.pid") in source
    assert str(tmp_path / "worker-tree.json") in source


def test_server_bootstrap_source_generates_and_compiles(tmp_path: Path) -> None:
    e2e = _load_e2e()
    ready, log = tmp_path / "ready", tmp_path / "sync.log"
    for sync_index in (1, 0):
        bootstrap = e2e._write_server_bootstrap(  # type: ignore[attr-defined]
            tmp_path,
            ready_file=ready,
            log_file=log,
            sync_tool="sweep_candidate",
            sync_index=sync_index,
        )
        source = bootstrap.read_text(encoding="utf-8")
        compile(source, str(bootstrap), "exec")
        assert '"event": "candidate_enter"' in source
        assert '"event": "candidate_ready"' in source
        assert '"event": "released"' in source
        assert "TICKET08_WORKER_MODULE" in source
        assert "controller_mod.WORKER_MODULE = worker_module" in source
        assert f"sync_index={sync_index}" in source
        assert str(ready) in source and str(log) in source
        # 取消观察与放行是同一次因果：不再有外部放行文件协议。
        assert "GO_FILE" not in source
        assert '"released_by": "cancel_event" if observed else "timeout"' in source


def test_disconnect_client_generates_bootstrap_before_connecting(tmp_path: Path) -> None:
    """断连客户端启动前，main 必须已生成禁用同步（sync_index=0）的 bootstrap。"""
    source = E2E_SCRIPT.read_text(encoding="utf-8")
    write_at = source.index('_write_server_bootstrap(workdir, ready_file=workdir / "disconnect-sync.ready"')
    connect_at = source.index("disconnect_client.start()")
    assert write_at < connect_at
    assert "sync_index=0" in source[write_at:connect_at]


def test_bootstrap_stub_runs_with_path_config(tmp_path: Path, monkeypatch: object) -> None:
    """真实执行生成物：stub 掉 ``serve``，断言 config 是 Path、同步点按索引生效。

    ``halcon_mcp.server`` 是包，不能让整包被替身顶掉；只替换其中被 import 的
    两个模块对象，执行完恢复。
    """
    import os
    import runpy
    import threading
    import time
    import types

    import halcon_mcp.runtime.controller as real_controller
    import halcon_mcp.server.runtime_mcp_server as real_server

    e2e = _load_e2e()
    captured: dict[str, object] = {}

    def fake_serve(config: object, *, allow_roots: object = ()) -> int:
        captured["config"] = config
        captured["allow_roots"] = allow_roots
        # 走一遍被包装的 run：1 号索引要停点等 cancel_event，0 号要直接返回。
        # runpy.run_path 不登记 sys.modules，生成物里的类就是本进程已导入的那个。
        module = real_controller
        request = types.SimpleNamespace(constants={"DynOffset": 10})
        cancel_event = threading.Event()
        if captured["sync_index"] == 1:
            threading.Thread(
                target=lambda: (time.sleep(0.05), cancel_event.set()), daemon=True
            ).start()
        # 取的是「此刻」类上的 run：包装器是在 serve 之前装上的，不能用测试开头
        # 捕获的旧引用（那会把包装直接跳过，测出来的就不是生成物行为）。
        started = time.monotonic()
        result = module.RuntimeController.run(object(), request, cancel_event=cancel_event)
        captured["elapsed"] = time.monotonic() - started
        captured["result"] = result
        return 0

    def run_original(self: object, request: object, **kwargs: object) -> str:
        captured["original_run_calls"] = captured.get("original_run_calls", 0) + 1
        return "original"

    original_run = real_controller.RuntimeController.run
    original_serve = real_server.serve
    real_server.serve = fake_serve  # type: ignore[assignment]
    try:
        for sync_index in (1, 0):
            # 每轮从「未包装」的类开始：包装器会改类属性，跨轮必须复位。
            real_controller.RuntimeController.run = run_original  # type: ignore[method-assign]
            # 生成物以固定模块名落在 workdir，runpy 读的是导入缓存；每轮清掉。
            sys.modules.pop(e2e.SERVER_BOOTSTRAP_MODULE, None)  # type: ignore[attr-defined]
            workdir = tmp_path / f"wd{sync_index}"
            workdir.mkdir()
            captured.clear()
            captured["sync_index"] = sync_index
            log = workdir / "sync.log"
            e2e._write_server_bootstrap(  # type: ignore[attr-defined]
                workdir, ready_file=workdir / "ready", log_file=log,
                sync_tool="sweep_candidate", sync_index=sync_index,
                # 不加同步点时会等满上限，测试里压小，避免 60 秒空转。
                max_wait=0.3,
            )
            monkeypatch.setenv(  # type: ignore[attr-defined]
                "TICKET08_ALLOW_ROOTS",
                os.pathsep.join([str(tmp_path / "a"), str(tmp_path / "b")]),
            )
            monkeypatch.setenv("TICKET08_RUNS_DIR", str(tmp_path / "runs"))  # type: ignore[attr-defined]
            monkeypatch.setenv("HALCON_MCP_RUNTIME_PYTHON", sys.executable)  # type: ignore[attr-defined]
            monkeypatch.setenv("TICKET08_WORKER_MODULE", "stub_worker_module")  # type: ignore[attr-defined]
            with pytest.raises(SystemExit) as exit_info:
                runpy.run_path(
                    str(workdir / f"{e2e.SERVER_BOOTSTRAP_MODULE}.py"),  # type: ignore[attr-defined]
                    run_name="__main__",
                )
            assert exit_info.value.code == 0  # serve 的返回值就是退出码

            config = captured["config"]
            assert isinstance(config, real_controller.RuntimeWorkerConfig)
            # 环境变量进来的是 str，进 config 前必须转成 Path（Worker 选择会 is_file()）。
            assert isinstance(config.python, Path) and config.python == Path(sys.executable)
            assert isinstance(config.runs_dir, Path)
            assert config.runs_dir == tmp_path / "runs"
            assert all(isinstance(root, Path) for root in config.allowed_roots)
            assert captured["original_run_calls"] == 1
            events = [
                json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()
            ]
            names = [event["event"] for event in events]
            if sync_index == 1:
                # 启用：进入 → 第一候选完成后 ready → 取消置位 → 立即放行。
                assert names == ["candidate_enter", "candidate_ready", "released"]
                assert events[-1]["observed"] is True
                assert events[-1]["released_by"] == "cancel_event"
            else:
                # 禁用：只有进入事件，第一候选不设停点、直接返回。
                assert names == ["candidate_enter"]
                assert captured["elapsed"] < 0.3
    finally:
        real_controller.RuntimeController.run = original_run  # type: ignore[method-assign]
        real_server.serve = original_serve  # type: ignore[assignment]
        sys.modules.pop(e2e.SERVER_BOOTSTRAP_MODULE, None)  # type: ignore[attr-defined]


