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
    # 同次采样还要记 wrapper 自己的父 PID，用来核对 ownership→wrapper→sleeper 链。
    assert '"sleeper_parent_pid_observed": _query_parent(sleeper.pid)' in source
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




# -- 树链判定与断连前置门禁（纯逻辑，不启动任何进程）----------------------


def _report(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "worker_pid": 120,
        "worker_start_time": "2026-10-26T10:38:04.7352825+08:00",
        "worker_parent_pid_observed": 100,
        "sleeper_pid": 200,
        "sleeper_parent_pid_observed": 120,
        "sleeper_start_time": "2026-10-26T10:38:04.7990228+08:00",
        "captured_at": "2026-10-26T10:38:05+0800",
    }
    base.update(overrides)
    return base


def test_tree_chain_direct_pid() -> None:
    e2e = _load_e2e()
    result = e2e.check_tree_report(  # type: ignore[attr-defined]
        _report(worker_pid=100, worker_parent_pid_observed=50, sleeper_parent_pid_observed=100),
        registered_pid=100,
    )
    assert result["chain_mode"] == "direct"
    assert result["chain_verified"] is True
    assert result["registered_pid_matches_wrapper"] is True


def test_tree_chain_via_venv_launcher_layer() -> None:
    """实测形态：登记 9164 → wrapper 13552 → sleeper 2432，父链衔接合法。"""
    e2e = _load_e2e()
    result = e2e.check_tree_report(  # type: ignore[attr-defined]
        _report(worker_pid=13552, worker_parent_pid_observed=9164,
                sleeper_parent_pid_observed=13552),
        registered_pid=9164,
    )
    assert result["chain_mode"] == "via_parent"
    assert result["chain_verified"] is True
    assert result["registered_pid_matches_wrapper"] is False
    assert result["wrapper_parent_links_registered"] is True


def test_tree_chain_rejects_half_report_and_missing_parent() -> None:
    e2e = _load_e2e()
    half = {"worker_pid": 13552, "sleeper_pid": 2432}
    result = e2e.check_tree_report(half, registered_pid=13552)  # type: ignore[attr-defined]
    assert result["chain_verified"] is False
    assert result["missing_fields"]

    # 父 PID 缺失：保留缺失事实，不把 None 判成「未出现启动层所以通过」。
    no_parent = _report(worker_pid=13552, worker_parent_pid_observed=None)
    result = e2e.check_tree_report(no_parent, registered_pid=9164)  # type: ignore[attr-defined]
    assert result["chain_verified"] is False
    assert result["chain_mode"] == "unlinked"
    assert result["wrapper_parent_pid_observed"] is None


def test_tree_chain_rejects_unrelated_chain() -> None:
    e2e = _load_e2e()
    result = e2e.check_tree_report(  # type: ignore[attr-defined]
        _report(worker_pid=777, worker_parent_pid_observed=555, sleeper_parent_pid_observed=666),
        registered_pid=9164,
    )
    assert result["chain_verified"] is False
    assert result["chain_mode"] == "unlinked"
    assert result["sleeper_parent_links_wrapper"] is False


def test_wait_tree_report_accepts_launcher_layer_without_waiting_full_timeout(
    tmp_path: Path,
) -> None:
    """带启动层时 wrapper PID ≠ 登记 PID，也必须立刻认定为就绪。"""
    import time

    e2e = _load_e2e()
    path = tmp_path / "worker-tree.json"
    path.write_text(json.dumps(_report(worker_pid=13552, worker_parent_pid_observed=9164,
                                       sleeper_parent_pid_observed=13552)), encoding="utf-8")
    started = time.monotonic()
    payload = e2e._wait_tree_report(path, registered_pid=9164, timeout=10.0)  # type: ignore[attr-defined]
    assert time.monotonic() - started < 2.0
    assert payload["worker_pid"] == 13552


def _fake_status(experiment_id: str, status: str, active: str | None) -> dict[str, object]:
    return {
        "worker_pid": 9164,
        "active_experiment": active,
        "experiments": [{"experiment_id": experiment_id, "status": status}],
    }


class _FakeClient:
    def __init__(self, statuses: list[dict[str, object]]) -> None:
        self.statuses = statuses
        self.closed = 0

    def start_tool_call(self, name: str, arguments: dict[str, object]) -> int:
        return 7

    def call_tool(self, name: str, arguments: dict[str, object]) -> dict[str, object]:
        # 轮询阶段会反复查；末条状态重放，模拟「一直就是这个终态」。
        return self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]

    def close_stdin(self) -> None:
        self.closed += 1

    def poll_messages(self, max_seconds: float = 0.0) -> list[dict[str, object]]:
        return []  # 没有错误回执


def test_disconnect_requires_experiment_still_running(tmp_path: Path) -> None:
    """实验已结束才断连 → 本次 FAIL 且不关 stdin（7495bca 的真实失败形态）。"""
    e2e = _load_e2e()
    client = _FakeClient([_fake_status("exp_done", "ok", None)])
    with pytest.raises(AssertionError):
        e2e.step_disconnect(  # type: ignore[attr-defined]
            client, script=tmp_path / "a.hdev", image=tmp_path / "a.png",
            runs_dir=tmp_path, connection_id="conn",
        )
    assert client.closed == 0


def test_disconnect_gate_passes_when_running_then_closes_stdin(tmp_path: Path) -> None:
    """running 且为活动实验 → 关 stdin；之后记录非 running 即无法完成清理断言。"""
    e2e = _load_e2e()
    client = _FakeClient([
        _fake_status("exp_live", "running", "exp_live"),
        _fake_status("exp_live", "running", "exp_live"),
    ])
    e2e.CLEANUP_MAX_SECONDS = 0.1  # type: ignore[attr-defined]
    e2e.DISCONNECT_DETECTION_MAX_SECONDS = 0.1  # type: ignore[attr-defined]
    e2e._wait_settled = lambda *a, **kw: {  # type: ignore[attr-defined]
        "exp_live": {"experiment_id": "exp_live", "status": "interrupted",
                     "stop": {"kind": "disconnect"}, "cleanup": {"finished": True}}
    }

    class _Proc:
        returncode = 0

        def wait(self, timeout: float | None = None) -> int:
            return 0

    client.proc = _Proc()  # type: ignore[attr-defined]
    result = e2e.step_disconnect(  # type: ignore[attr-defined]
        client, script=tmp_path / "a.hdev", image=tmp_path / "a.png",
        runs_dir=tmp_path, connection_id="conn",
    )
    assert client.closed == 1
    assert result["sleeper"] == {"pid": None, "source": "none"}
