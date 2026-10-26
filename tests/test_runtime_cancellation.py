"""Ticket #8：取消信号与连接/实验归属的最小契约（纯逻辑，不需要 HALCON）。

这两块是取消传递的地基：控制器只认 ``is_set()``，因此信号必须能从 MCP 的
anyio 事件桥接到 Worker 轮询线程；归属表必须能回答「这个实验属于哪个连接、
中断原因是什么、清理是否完成」。
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from halcon_mcp.runtime.cancellation import (
    CANCEL_DETECTION_MAX_MS,
    CLEANUP_MAX_SECONDS,
    DISCONNECT_DETECTION_MAX_SECONDS,
    CancellationSignal,
    ExperimentRecord,
    ExperimentRegistry,
    new_connection_id,
)


class _FakeEvent:
    """模拟 ``anyio.Event``：``is_set()`` 可在任意线程读。"""

    def __init__(self) -> None:
        self._flag = False

    def set(self) -> None:
        self._flag = True

    def is_set(self) -> bool:
        return self._flag


def test_signal_is_not_set_by_default() -> None:
    signal = CancellationSignal()
    assert signal.is_set() is False
    assert signal.snapshot() == {"cancelled": False, "source": None, "reason": None}


def test_signal_reports_source_and_reason() -> None:
    signal = CancellationSignal()
    signal.set(source="client_cancel", reason="client sent notifications/cancelled")
    assert signal.is_set() is True
    snap = signal.snapshot()
    assert snap["cancelled"] is True
    assert snap["source"] == "client_cancel"
    assert "notifications/cancelled" in str(snap["reason"])


def test_signal_mirrors_peer_event_from_another_thread() -> None:
    """MCP 的 anyio.Event 在事件循环线程置位，控制器在 Worker 轮询线程读。"""
    peer = _FakeEvent()
    signal = CancellationSignal(peer_event=peer)
    assert signal.is_set() is False

    def flip() -> None:
        time.sleep(0.05)
        peer.set()

    thread = threading.Thread(target=flip)
    thread.start()
    deadline = time.monotonic() + 2.0
    while not signal.is_set() and time.monotonic() < deadline:
        time.sleep(0.01)
    thread.join()
    assert signal.is_set() is True
    # 来源记录为主动取消：对外 stop.kind 只有 client_cancel 一个值。
    assert signal.snapshot()["source"] == "client_cancel"


def test_signal_set_is_idempotent_and_keeps_first_reason() -> None:
    signal = CancellationSignal()
    signal.set(source="client_cancel", reason="first")
    signal.set(source="disconnect", reason="second")
    snap = signal.snapshot()
    assert snap["source"] == "client_cancel"
    assert snap["reason"] == "first"


def test_connection_ids_are_unique_and_prefixed() -> None:
    first, second = new_connection_id(), new_connection_id()
    assert first != second
    assert first.startswith("conn_")


def test_registry_tracks_ownership_per_connection(tmp_path: Path) -> None:
    registry = ExperimentRegistry(path=tmp_path / "ownership.json")
    record = registry.begin(
        connection_id="conn_a",
        experiment_id="sweep_1",
        kind="sweep",
        label="DynOffset sweep",
        evidence_dir=str(tmp_path / "evidence"),
    )
    assert isinstance(record, ExperimentRecord)
    assert record.status == "running"
    assert [item.experiment_id for item in registry.active("conn_a")] == ["sweep_1"]
    assert registry.active("conn_b") == []

    finished = registry.finish("sweep_1", status="cancelled", stop={"kind": "client_cancel"})
    assert finished is not None
    assert finished.status == "cancelled"
    assert finished.stop == {"kind": "client_cancel"}
    assert registry.active("conn_a") == []


def test_registry_persists_and_marks_disconnect(tmp_path: Path) -> None:
    path = tmp_path / "ownership.json"
    registry = ExperimentRegistry(path=path)
    registry.begin(
        connection_id="conn_a", experiment_id="sweep_1", kind="sweep", label="sweep"
    )
    registry.begin(
        connection_id="conn_b", experiment_id="sweep_2", kind="sweep", label="other"
    )
    marked = registry.mark_disconnected("conn_a")
    assert [item.experiment_id for item in marked] == ["sweep_1"]
    assert registry.active("conn_a") == []
    # 另一个连接的实验不受影响：只清理本连接资源。
    assert [item.experiment_id for item in registry.active("conn_b")] == ["sweep_2"]

    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["records"]["sweep_1"]["status"] == "disconnected"
    assert payload["records"]["sweep_1"]["stop"]["kind"] == "disconnect"
    assert payload["records"]["sweep_2"]["status"] == "running"


def test_registry_write_failure_is_observable(tmp_path: Path) -> None:
    """落盘失败必须可观察：回执不能声称「历史已保存」而磁盘上什么都没写。"""
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory", encoding="utf-8")
    # 父路径是文件 → 目录无法创建 → 写入必然失败。
    registry = ExperimentRegistry(path=blocker / "ownership.json")
    assert registry.last_write_error is None

    registry.begin(connection_id="conn_a", experiment_id="exp_1", kind="run")

    assert registry.last_write_error is not None
    assert "Error" in registry.last_write_error or "Errno" in registry.last_write_error
    assert not (blocker / "ownership.json").exists()


def test_registry_does_not_erase_records_written_by_another_instance(
    tmp_path: Path,
) -> None:
    """同一文件被两个实例持有：一方落盘不得抹掉另一方已经写下的记录。

    父进程预置记录、服务端登记实验就是这种形态；整表覆盖会让后写者清空先写者。
    """
    path = tmp_path / "ownership.json"
    first = ExperimentRegistry(path=path)
    first.begin(connection_id="conn_a", experiment_id="exp_a", kind="run")

    second = ExperimentRegistry(path=path)
    second.begin(connection_id="conn_b", experiment_id="exp_b", kind="sweep")
    # 第一个实例再落盘一次（只知道自己那条记录）。
    first.merge_cleanup("exp_a", started=True)

    on_disk = json.loads(path.read_text(encoding="utf-8"))["records"]
    assert "exp_a" in on_disk, "先写者的记录不能被抹掉"
    assert "exp_b" in on_disk, "后写者的记录必须保留"
    assert on_disk["exp_a"]["cleanup"]["started"] is True


def test_concurrent_flush_keeps_final_status_and_cleanup_together(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """同一实例两个写手交错落盘：终态与清理证据必须同时留在最终文件里。

    受控交错（复现协调指出的序列）：线程 A 取完快照后在 ``os.replace`` 之前让出，
    线程 B 完整写完终态并落盘，随后 A 才 replace。若 ``os.replace`` 不在临界区
    内，A 的旧快照会把 B 的终态回退掉。
    """
    from halcon_mcp.runtime import cancellation

    path = tmp_path / "ownership.json"
    registry = ExperimentRegistry(path=path)
    registry.begin(connection_id="conn_a", experiment_id="exp_1", kind="run")

    reached = threading.Event()
    released = threading.Event()
    real_replace = os.replace

    def controlled_replace(src: str, dst: str) -> None:
        if threading.current_thread().name == "writer-a" and not reached.is_set():
            reached.set()
            # B 只有在这里才可能推进；若 A 持锁，B 进不来，等待超时后照常放行，
            # 此时磁盘上必然已是 A 之后的最新快照。
            released.wait(1.0)
        real_replace(src, dst)

    monkeypatch.setattr(cancellation.os, "replace", controlled_replace)

    def writer_a() -> None:
        registry.merge_cleanup("exp_1", started=True)

    def writer_b() -> None:
        assert reached.wait(5), "线程 A 未到达交错点"
        registry.finish("exp_1", status="cancelled", stop={"kind": "disconnect"})
        released.set()

    thread_a = threading.Thread(target=writer_a, name="writer-a")
    thread_b = threading.Thread(target=writer_b, name="writer-b")
    thread_a.start()
    thread_b.start()
    thread_a.join(10)
    thread_b.join(10)

    record = json.loads(path.read_text(encoding="utf-8"))["records"]["exp_1"]
    assert record["status"] == "cancelled", "终态被旧快照回退"
    assert record["stop"]["kind"] == "disconnect"
    assert (record["cleanup"] or {}).get("started") is True, "清理证据被旧快照回退"


def test_latency_bounds_are_conservative_and_testable() -> None:
    assert 0 < CANCEL_DETECTION_MAX_MS <= 1000
    assert 0 < CLEANUP_MAX_SECONDS <= 30
    assert 0 < DISCONNECT_DETECTION_MAX_SECONDS <= 10


# ---------------------------------------------------------------------------
# 取消向控制器与实验编排的传递（工具层接缝，不需要 HALCON）
# ---------------------------------------------------------------------------

from halcon_mcp.runtime import tools as runtime_tools  # noqa: E402


class _CancelAwareController:
    """记录每个请求收到的 cancel_event，并按脚本决定是否「运行中被取消」。"""

    def __init__(self, *, cancel_after: int = 0, status: str = "ok") -> None:
        self.cancel_after = cancel_after
        self.status = status
        self.calls = 0
        # 候选级独立计数：calls 统计所有控制器入口，这里只统计真正开始的候选。
        self.run_requests: list[Any] = []
        self.seen: list[Any] = []
        self.experiment_seen: list[Any] = []

    def _observe(self, cancel_event: Any) -> None:
        self.calls += 1
        self.seen.append(cancel_event)
        if self.cancel_after and self.calls >= self.cancel_after and cancel_event is not None:
            cancel_event.set()

    def run(self, request: Any, *, cancel_event: Any = None) -> dict[str, Any]:
        self.run_requests.append(request)
        self._observe(cancel_event)
        cancelled = cancel_event is not None and cancel_event.is_set()
        return {
            "ok": not cancelled,
            "run_id": f"run_cancel_{self.calls:03d}",
            "status": "cancelled" if cancelled else self.status,
            "exit_status": 130 if cancelled else 0,
            "duration_ms": 1.0,
            "halcon_version": "24.11.1.0",
            "script": str(request.script),
            "script_sha256": "a" * 64,
            "executed_script_sha256": "b" * 64,
            "constants_applied": {},
            "constants_skipped": {},
            "inputs": [],
            "variables": {},
            "run_dir": str(Path("tmp") / "runs" / f"run_cancel_{self.calls:03d}"),
        }

    def validate(self, request: Any, *, cancel_event: Any = None) -> dict[str, Any]:
        self._observe(cancel_event)
        return {"ok": True, "run_id": "run_validate", "status": "ok", "exit_status": 0}

    def inspect(self, request: Any, *, cancel_event: Any = None) -> dict[str, Any]:
        self._observe(cancel_event)
        return {"ok": True, "run_id": request.run_id, "status": "ok"}

    def release_objects(self, run_id: str, *, cancel_event: Any = None) -> dict[str, Any]:
        self._observe(cancel_event)
        return {"ok": True, "released": [run_id]}

    def view(self, action: str, payload: Any, *, image_path: Any = None,
             timeout_seconds: float = 60.0, cancel_event: Any = None) -> dict[str, Any]:
        self._observe(cancel_event)
        return {"ok": True, "status": "ok", "view_id": "view_x"}

    def experiment(self, action: str, payload: Any, *, run_id: str,
                   timeout_seconds: float = 30.0, cancel_event: Any = None,
                   deadline_at: float | None = None) -> dict[str, Any]:
        self.experiment_seen.append(cancel_event)
        return {"ok": False, "error": {"kind": "unsupported", "message": action}}


def _cancel_ctx(controller: Any, workdir: Path) -> runtime_tools.RuntimeToolContext:
    return runtime_tools.RuntimeToolContext(controller=controller, runs_dir=workdir / "runs")


def test_run_hdevelop_forwards_cancel_event(workdir: Path) -> None:
    controller = _CancelAwareController()
    ctx = _cancel_ctx(controller, workdir)
    event = CancellationSignal()
    runtime_tools.run_hdevelop(ctx, "coin.hdev", cancel_event=event)
    assert controller.seen == [event]


def test_validate_hdevelop_forwards_cancel_event(workdir: Path) -> None:
    controller = _CancelAwareController()
    ctx = _cancel_ctx(controller, workdir)
    event = CancellationSignal()
    runtime_tools.validate_hdevelop(ctx, "coin.hdev", cancel_event=event)
    assert controller.seen == [event]


def test_sweep_cancel_lands_while_first_candidate_is_returning(workdir: Path) -> None:
    """受控同步点：第一候选即将返回时阻塞，外部确认取消已接收后再放行。

    与「运行中被取消」不同：这里取消信号在第一候选**已经跑完、尚未返回**的
    同步点上送达。放行后第一候选按取消结束，后续候选独立计数证明从未开始。
    """
    entered = threading.Event()
    release = threading.Event()
    signal = CancellationSignal()

    class _BlockingController(_CancelAwareController):
        def run(self, request: Any, *, cancel_event: Any = None) -> dict[str, Any]:
            result = super().run(request, cancel_event=cancel_event)
            if len(self.run_requests) == 1:
                # 第一候选执行完毕、结果尚未返回：停在这里等外部取消确认。
                entered.set()
                assert release.wait(10), "受控同步点未被放行"
            return result

    controller = _BlockingController()
    ctx = _cancel_ctx(controller, workdir)
    outcome: dict[str, Any] = {}

    def run_sweep() -> None:
        outcome["result"] = runtime_tools.sweep_parameters(
            ctx,
            "coin.hdev",
            {"DynOffset": {"values": [3, 4, 5, 6]}},
            cancel_event=signal,
        )

    worker = threading.Thread(target=run_sweep)
    worker.start()
    assert entered.wait(10), "第一候选未到达受控同步点"
    assert signal.is_set() is False, "此时外部尚未取消"
    assert len(controller.run_requests) == 1, "第二候选不得开始"

    # 外部取消已接收（信号已置位）——此时第一候选仍在同步点上。
    signal.set(source="client_cancel", reason="client sent notifications/cancelled")
    assert signal.is_set() is True
    release.set()
    worker.join(20)
    assert not worker.is_alive(), "取消放行后 sweep 必须结束"

    result = outcome["result"]
    assert result["stopped_early"] is True
    assert result["stop"]["kind"] == "client_cancel"
    # 独立计数：同步点之后没有任何候选进入控制器。
    assert len(controller.run_requests) == 1, "取消确认后不得再调度后续候选"
    assert [item["candidate_index"] for item in result["candidates_not_run"]] == [2, 3, 4]
    assert result["candidates_run"] == 1


def test_sweep_forwards_cancel_event_and_stops_scheduling(workdir: Path) -> None:
    """候选运行中被取消：当前候选结束、后续候选不再调度、回执说明来源。"""
    controller = _CancelAwareController(cancel_after=1)
    ctx = _cancel_ctx(controller, workdir)
    signal = CancellationSignal()
    result = runtime_tools.sweep_parameters(
        ctx,
        "coin.hdev",
        {"DynOffset": {"values": [3, 4, 5, 6]}},
        cancel_event=signal,
    )
    assert result["ok"] is True
    assert controller.calls == 1, "取消后不得继续执行候选"
    # 候选级独立计数：只有第一个候选真正进入控制器。候选 2..N 从未开始，
    # 不能靠「入口总数」推断——取消后任何再次进入都是回归。
    assert len(controller.run_requests) == 1, "第二个候选不得进入 _run_candidate 的控制器调用"
    assert controller.run_requests[0].constants["DynOffset"] == 3, (
        controller.run_requests[0].constants
    )
    assert [item["candidate_index"] for item in result["candidates_not_run"]] == [2, 3, 4]
    assert result["candidates_run"] == 1
    assert result["stopped_early"] is True
    assert {item["status"] for item in result["candidates_not_run"]} == {"not_run"}
    assert result["stop"]["kind"] == "client_cancel"
    assert "取消" in result["stop"]["reason"]


def test_sweep_reports_disconnect_as_its_own_stop_kind(workdir: Path) -> None:
    controller = _CancelAwareController(cancel_after=1)
    ctx = _cancel_ctx(controller, workdir)
    signal = CancellationSignal()
    signal.set(source="disconnect", reason="MCP 客户端连接已断开")
    result = runtime_tools.sweep_parameters(
        ctx, "coin.hdev", {"DynOffset": {"values": [3, 4, 5]}}, cancel_event=signal
    )
    assert result["stop"]["kind"] == "disconnect"
    assert "断连" in result["stop"]["reason"]


def test_sweep_without_cancel_has_no_stop_block(workdir: Path) -> None:
    controller = _CancelAwareController()
    ctx = _cancel_ctx(controller, workdir)
    result = runtime_tools.sweep_parameters(
        ctx, "coin.hdev", {"DynOffset": {"values": [3, 4]}}
    )
    assert result["stop"] is None
    assert result["stopped_early"] is False
