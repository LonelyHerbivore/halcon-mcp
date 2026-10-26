"""Ticket #8 AC4：失败原因必须留在归属历史里（纯内存，无 stdio/HALCON/子进程）。

覆盖的缺口与对应断言：

- 执行路径直接抛异常：归属记录带真实 ``exception_type`` / ``message``；
- 取消置位后抛错：``stop`` 记中断来源，``failure`` 记异常来源，互不覆盖；
- 回放（``_CallRunner``）异常：工具线程拿到 ``_CallInterrupted`` 后
  ``runner.wait()`` 抛错时，失败明细同样落表；
- 已标 disconnected（``stop.kind=disconnect``）之后才出现的异常：终态与来源
  原样，失败明细仍可读取并能重载；
- 无异常、仅取消：``failure`` 保持 ``None``；
- 已 failed 之后取消、且没有新失败：不抹掉旧明细；
- 结果里已有可靠的结构化 ``failure``：原样保留，不从文本猜类型；
- 真实 ``execute`` 的 ``finally`` 合并 ``cleanup`` 时不覆盖失败明细；
- 旧归属文件缺 ``failure`` 字段：照常读回；新字段写入后能重载。

全部用内存替身：``_Ownership`` 直接构造，``call`` 是本地函数。
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from halcon_mcp.runtime.cancellation import (
    SOURCE_CLIENT_CANCEL,
    SOURCE_DISCONNECT,
    ExperimentRegistry,
)
from halcon_mcp.server.runtime_mcp_server import _CallInterrupted, _Ownership


def _ownership(tmp: Path) -> _Ownership:
    return _Ownership(
        connection_id="conn_failure",
        registry=ExperimentRegistry(path=tmp / "ownership.json"),
        service_kennung=None,
        controller=None,
    )


def _only(ownership: _Ownership) -> Any:
    records = ownership.registry.all()
    assert len(records) == 1, records
    return records[0]


def _make_active(ownership: _Ownership) -> Any:
    from halcon_mcp.server.runtime_mcp_server import ActiveExperiment

    return ActiveExperiment(
        connection_id=ownership.connection_id,
        registry=ownership.registry,
        kind="run",
        label="failure-history",
    )


def test_direct_exception_is_recorded_with_real_type(tmp_path: Path) -> None:
    ownership = _ownership(tmp_path)

    def call(_signal: Any) -> dict[str, Any]:
        raise ConnectionResetError("Worker 管道断开（测试替身）")

    try:
        ownership.execute(_NOCONTEXT, tool="run_hdevelop", call=call)
    except ConnectionResetError as exc:
        client_error = exc
    else:  # pragma: no cover - 必须抛给调用方
        raise AssertionError("执行异常必须原样交给调用方")

    record = _only(ownership)
    assert str(client_error) in record.failure["message"]
    assert "Worker 管道断开" in record.failure["message"]
    assert record.failure["exception_type"] == "ConnectionResetError"
    assert record.status == "failed"
    assert record.stop is None


def test_cancel_then_exception_keeps_stop_and_failure_together(tmp_path: Path) -> None:
    """取消置位后 ``call`` 抛错：``stop`` 记中断来源，``failure`` 记异常来源。

    取消在 ``call`` 内部同步置位（不依赖 peer 事件或线程时序）；``call`` 自己抛错，
    因此工具线程走通用异常分支。
    """
    ownership = _ownership(tmp_path)

    def call(signal: Any) -> dict[str, Any]:
        signal.set(source=SOURCE_CLIENT_CANCEL, reason="测试：call 内先取消")
        raise RuntimeError("Worker 在取消清理时崩溃（测试替身）")

    try:
        ownership.execute(_NOCONTEXT, tool="run_hdevelop", call=call)
    except RuntimeError:
        pass
    else:  # pragma: no cover - 必须抛给调用方
        raise AssertionError("异常必须原样交给调用方")

    record = _only(ownership)
    assert record.status == "cancelled", record.as_dict()
    assert record.stop["kind"] == SOURCE_CLIENT_CANCEL
    assert record.stop["reason"] == "测试：call 内先取消"
    assert "Worker 在取消清理时崩溃" in record.failure["message"]
    assert record.failure["exception_type"] == "RuntimeError"


def test_replay_exception_is_recorded(tmp_path: Path) -> None:
    """取消线程回放（``_CallRunner``）抛错：工具线程先拿到 ``_CallInterrupted``，
    再从 ``runner.wait()`` 拿到回放异常；失败明细要落表，终态仍按取消记。

    ``signal.set`` 同步触发 ``runner.cancel()``，后者在 ``thread.start()`` 之前就把
    ``_started`` 置真，因此 ``raise _CallInterrupted()`` 之后回放路径必然已登记；
    ``attempts == 2`` 是这条路径真的走到的直接证据。
    """
    ownership = _ownership(tmp_path)
    replay_error = FileNotFoundError("回放时 Worker 已消失（测试替身）")
    attempts = {"n": 0}

    def call(signal: Any) -> dict[str, Any]:
        attempts["n"] += 1
        if attempts["n"] == 1:
            signal.set(source=SOURCE_CLIENT_CANCEL, reason="测试：回放前取消")
            raise _CallInterrupted()
        assert signal.is_set()
        raise replay_error

    try:
        ownership.execute(_NOCONTEXT, tool="run_hdevelop", call=call)
    except FileNotFoundError as exc:
        assert exc is replay_error
    else:  # pragma: no cover - 必须有异常
        raise AssertionError("回放异常必须交给调用方")

    assert attempts["n"] == 2, "必须真正走到回放路径"
    record = _only(ownership)
    assert record.failure is not None, record.as_dict()
    assert record.failure["exception_type"] == "FileNotFoundError"
    assert "回放时 Worker 已消失" in record.failure["message"]
    assert record.status == "cancelled"
    assert record.stop["kind"] == SOURCE_CLIENT_CANCEL


def test_exception_after_disconnect_keeps_status_and_stop(tmp_path: Path) -> None:
    """真实 ``execute``：``call`` 内先把记录标成 disconnected、置位断连来源再抛错。

    走旧 ``execute``/``_settle`` 既有门控：终态与 ``stop`` 保持原流程写出的值，
    失败明细另存且可重载。
    """
    ownership = _ownership(tmp_path)
    state: dict[str, Any] = {}

    def call(signal: Any) -> dict[str, Any]:
        with ownership._lock:
            index = next(
                record.experiment_id
                for record in ownership.registry.all()
                if record.status == "running"
            )
        ownership.registry.finish(
            index,
            status="disconnected",
            stop={"kind": SOURCE_DISCONNECT, "reason": "MCP 客户端连接已断开"},
        )
        signal.set(source=SOURCE_DISCONNECT, reason="MCP 客户端连接已断开")
        state["experiment_id"] = index
        raise ConnectionAbortedError("断连后才浮现（测试替身）")

    try:
        ownership.execute(_NOCONTEXT, tool="run_hdevelop", call=call)
    except ConnectionAbortedError:
        pass
    else:  # pragma: no cover - 必须抛给调用方
        raise AssertionError("异常必须交给调用方")

    record = _only(ownership)
    assert record.status in ("disconnected", "cancelled"), record.as_dict()
    assert record.stop["kind"] == SOURCE_DISCONNECT
    assert record.failure["exception_type"] == "ConnectionAbortedError"

    reloaded = ExperimentRegistry(path=tmp_path / "ownership.json").get(state["experiment_id"])
    assert reloaded is not None
    assert reloaded.failure["exception_type"] == "ConnectionAbortedError"
    assert reloaded.stop["kind"] == SOURCE_DISCONNECT


def test_cancel_without_exception_leaves_failure_none(tmp_path: Path) -> None:
    ownership = _ownership(tmp_path)

    def call(signal: Any) -> dict[str, Any]:
        signal.set(source=SOURCE_CLIENT_CANCEL, reason="测试：仅取消")
        return {"status": "cancelled", "candidates_run": 1}

    ownership.execute(_NOCONTEXT, tool="run_hdevelop", call=call)

    record = _only(ownership)
    assert record.status == "cancelled", record.as_dict()
    assert record.failure is None


def test_old_failure_survives_later_settle_without_new_failure(tmp_path: Path) -> None:
    """已 failed 且带明细之后再取消、且没有新的失败：旧明细不得被抹掉。"""
    ownership = _ownership(tmp_path)
    active = _make_active(ownership)
    body = {"exception_type": "WorkerCrashed", "message": "先前的失败（测试替身）"}
    ownership._record_failure(active, body)
    ownership._settle(active, fallback_status="failed")

    active.signal.set(source=SOURCE_CLIENT_CANCEL, reason="测试：之后的取消")
    ownership.settle_active(active, None)

    record = _only(ownership)
    assert record.failure == body
    # 已公布的失败终态不被随后的取消改写；标记的用途是「旧明细仍在」。
    assert record.status == "failed"


def test_structured_failure_from_result_is_preserved(tmp_path: Path) -> None:
    ownership = _ownership(tmp_path)
    active = _make_active(ownership)

    structured = {
        "kind": "timeout",
        "message": "运行超过 1.0s 未完成",
        "process_alive": False,
    }
    ownership.settle_active(
        active,
        {"status": "timeout", "stop": None, "failure": structured},
    )

    record = _only(ownership)
    assert record.failure == structured
    assert record.failure["kind"] == "timeout"


def test_finally_cleanup_merge_keeps_failure(tmp_path: Path) -> None:
    """真实 ``execute`` 的 ``finally`` 会合并 ``cleanup``：失败明细不得被合并覆盖。"""
    ownership = _ownership(tmp_path)

    def call(_signal: Any) -> dict[str, Any]:
        raise MemoryError("finally 之前写入（测试替身）")

    try:
        ownership.execute(_NOCONTEXT, tool="run_hdevelop", call=call)
    except MemoryError:
        pass
    else:  # pragma: no cover - 必须有异常
        raise AssertionError("异常必须交给调用方")

    record = _only(ownership)
    assert record.failure["exception_type"] == "MemoryError"
    assert "finally 之前写入" in record.failure["message"]
    assert "elapsed_seconds" in record.cleanup, "execute 的 finally 必须已合并 cleanup"
    assert record.status == "failed"


def test_old_history_without_failure_loads_and_new_field_roundtrips(tmp_path: Path) -> None:
    path = tmp_path / "ownership.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "records": {
                    "exp_old": {
                        "connection_id": "conn_old",
                        "experiment_id": "exp_old",
                        "kind": "run",
                        "status": "cancelled",
                        "stop": {"kind": SOURCE_DISCONNECT},
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    old = ExperimentRegistry(path=path).get("exp_old")
    assert old is not None
    assert old.failure is None
    assert old.status == "cancelled"

    registry = ExperimentRegistry(path=path)
    registry.begin(connection_id="conn_new", experiment_id="exp_new", kind="run")
    registry.update(
        "exp_new",
        failure={"exception_type": "WorkerCrashed", "message": "新字段（测试替身）"},
    )

    reloaded = ExperimentRegistry(path=path).get("exp_new")
    assert reloaded is not None
    assert reloaded.failure == {"exception_type": "WorkerCrashed", "message": "新字段（测试替身）"}
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["records"]["exp_new"]["failure"]["exception_type"] == "WorkerCrashed"
    # 旧记录在重写之后仍保持原样子集。
    assert payload["records"]["exp_old"]["stop"]["kind"] == SOURCE_DISCONNECT


_NOCONTEXT: Any = None
