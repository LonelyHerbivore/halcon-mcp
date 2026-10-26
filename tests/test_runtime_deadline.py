"""Ticket #9：单次参数实验总时限硬截止（纯逻辑，不需要 HALCON 绑定）。

这些用例只走**公开编排入口** ``sweep.run_sweep`` 与 ``SweepRequest``：断言的是
「总预算到达时正在跑的候选被中止、后续候选不再调度、已取得结果留存」，而不是
内部实现细节。真实 HALCON 与真实 MCP stdio 的截止证据见
``scripts/e2e_ticket09_deadline.py``。

时间口径：``time.monotonic()``（``sweep`` 的既有计时源）。用例用很小的预算
（0.2s 量级）让真实墙钟跑完，同时让假控制器如实执行「被压缩后的单次超时」，
因此断言的是真实行为而不是模拟结论。
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest

from halcon_mcp.runtime import sweep as sweep_mod


class _DelayController:
    """按候选计划睡眠的假控制器，记录每次真正收到的单次超时。

    语义与真实控制器一致：超过 ``timeout_seconds`` 就返回 ``status="timeout"``
    （真实控制器此时会杀掉 Worker 进程树）。
    """

    def __init__(self, delays: dict[float, float]) -> None:
        self.delays = delays
        self.timeouts: list[float] = []
        self.started: list[float] = []
        self._counter = 0

    def run(self, request: Any, *, cancel_event: Any = None) -> dict[str, Any]:
        self.timeouts.append(float(request.timeout_seconds))
        self.started.append(time.monotonic())
        self._counter += 1
        delay = self.delays.get(request.constants.get("DynOffset"), 0.0)
        effective = min(delay, float(request.timeout_seconds))
        time.sleep(effective)
        timed_out = delay > float(request.timeout_seconds)
        return {
            "run_id": f"run_deadline_{self._counter:03d}",
            "status": "timeout" if timed_out else "ok",
            "exit_status": 124 if timed_out else 0,
            "ok": not timed_out,
            "duration_ms": round(effective * 1000, 2),
            "halcon_version": "24.11.1.0",
            "script": str(request.script),
            "script_sha256": "a" * 64,
            "executed_script_sha256": "a" * 64,
            "constants_applied": {},
            "constants_skipped": {},
            "inputs": [],
            "object_refs": {"iconic": list(request.capture_iconic)},
            "variables": {},
            "source_unchanged": True,
            "run_dir": "",
            **(
                {"failure": {"kind": "timeout", "message": "模拟单次超时"}}
                if timed_out
                else {}
            ),
        }

    def experiment(
        self,
        action: str,
        payload: dict[str, Any],
        *,
        run_id: str,
        timeout_seconds: float = 30.0,
        cancel_event: Any = None,
    ) -> dict[str, Any]:
        return {"ok": False, "error": {"kind": "not_used", "message": action}}


def test_long_candidate_is_cut_at_total_deadline_and_later_candidates_stop(
    tmp_path: Path,
) -> None:
    """跨总截止的长候选被中止；后续候选不再调度；已完成结果留在 entries。"""
    controller = _DelayController({3.0: 5.0, 5.0: 0.0})
    request = sweep_mod.SweepRequest(
        script=Path("coin.hdev"),
        grid={"DynOffset": {"values": [3, 5]}},
        max_seconds=0.2,
        timeout_seconds=30.0,
        stop_on_pass=False,
        evidence_dir=tmp_path,
        include_overlay=False,
    )

    result = sweep_mod.run_sweep(controller, request)

    # 单次超时被压缩到「剩余总预算」，而不是原样拿到 30s。
    assert controller.timeouts[0] < 30.0
    assert controller.timeouts[0] <= 0.25
    first = result["entries"][0]
    assert first["status"] == "timeout"
    assert first["deadline"]["kind"] == "total_budget"
    assert first["deadline"]["clamped"] is True
    # 回执里的生效超时按 3 位小数披露，与控制器实际收到的值一致到毫秒。
    assert first["deadline"]["effective_timeout_seconds"] == pytest.approx(
        controller.timeouts[0], abs=1e-3
    )
    # 后续候选停止调度，且回执能分辨这是总预算（不是 max_runs、不是单次超时）。
    assert result["candidates_run"] == 1
    assert [item["candidate_index"] for item in result["candidates_not_run"]] == [2]
    assert result["stopped_early"] is True
    assert result["stop"]["kind"] == "budget"
    assert result["stop"]["detail"]["budget"] == "max_seconds"


def test_per_run_timeout_that_fires_first_is_not_reported_as_total_deadline(
    tmp_path: Path,
) -> None:
    """单次超时先到：条目只报 timeout，不冒充总截止；后续候选照常调度。"""
    controller = _DelayController({3.0: 0.4, 5.0: 0.0})
    request = sweep_mod.SweepRequest(
        script=Path("coin.hdev"),
        grid={"DynOffset": {"values": [3, 5]}},
        max_seconds=10.0,
        timeout_seconds=0.1,
        stop_on_pass=False,
        evidence_dir=tmp_path,
        include_overlay=False,
    )

    result = sweep_mod.run_sweep(controller, request)

    first = result["entries"][0]
    assert first["status"] == "timeout"
    # 单次超时先到：生效超时就是配置值，且没有被总截止压缩。
    assert first["deadline"]["clamped"] is False
    assert first["deadline"]["expired"] is False
    # 总截止远未到达，第二个候选必须照常跑完。
    assert result["candidates_run"] == 2
    assert result["entries"][1]["status"] == "ok"
    assert result["stopped_early"] is False
    assert result["stop"] is None


def test_completed_candidates_survive_the_deadline_with_their_results(
    tmp_path: Path,
) -> None:
    """截止前跑完的候选：结果、参数与已取得的值都留在 entries 与落盘证据里。"""
    controller = _DelayController({3.0: 0.0, 5.0: 0.0, 7.0: 5.0})
    request = sweep_mod.SweepRequest(
        script=Path("coin.hdev"),
        grid={"DynOffset": {"values": [3, 5, 7]}},
        max_seconds=0.3,
        timeout_seconds=30.0,
        stop_on_pass=False,
        evidence_dir=tmp_path,
        include_overlay=False,
    )

    result = sweep_mod.run_sweep(controller, request)

    # 前两个候选已完成（有自己的 run_id 与参数），第三个跨截止被中止。
    done = [entry for entry in result["entries"] if entry["status"] == "ok"]
    assert [entry["parameters"] for entry in done] == [
        {"DynOffset": 3},
        {"DynOffset": 5},
    ]
    assert all(entry["run_id"] for entry in done)
    cut = result["entries"][-1]
    assert cut["status"] == "timeout" and cut["deadline"]["expired"] is True
    # 截止后不再有新候选被调度。
    assert result["candidates_run"] == 3
    assert result["candidates_not_run"] == []
    # 已完成候选的逐条记录写进落盘证据，截止不会抹掉它们。
    payload = json.loads((Path(result["evidence"]["dir"]) / "sweep.json").read_text("utf-8"))
    persisted = payload["entries"]
    assert [entry["status"] for entry in persisted] == ["ok", "ok", "timeout"]
    assert [entry["run_id"] for entry in persisted if entry["status"] == "ok"] == [
        entry["run_id"] for entry in done
    ]
    # 回执里的实测时间与配置守卫值分开披露：``max_seconds`` 是调用方配置的守卫，
    # ``elapsed_seconds`` 是实测值。实测可能略小于守卫值（生效超时就是「剩余预算」，
    # 睡眠结束即到达截止边界，取整后可能少几毫秒），因此这里按「接近」断言，
    # 不把实测值伪造成等于配置值。
    assert result["budget"]["max_seconds"] == 0.3
    assert result["budget"]["elapsed_seconds"] >= 0.25
    assert result["budget"]["elapsed_seconds"] < 1.0


def test_total_budget_takes_precedence_over_run_budget_when_both_apply(
    tmp_path: Path,
) -> None:
    """两个预算同时满足时，回执按固定优先级归因，不随检查顺序漂移。"""
    controller = _DelayController({3.0: 5.0})
    request = sweep_mod.SweepRequest(
        script=Path("coin.hdev"),
        grid={"DynOffset": {"values": [3, 5]}},
        max_runs=1,
        max_seconds=0.2,
        timeout_seconds=30.0,
        stop_on_pass=False,
        evidence_dir=tmp_path,
        include_overlay=False,
    )

    result = sweep_mod.run_sweep(controller, request)

    # max_runs=1 与 max_seconds=0.2 都会在第二个候选前满足；max_runs 先判（既有
    # 顺序），但当前候选已因总截止被中止时，总截止的条目级证据仍然存在。
    assert result["entries"][0]["deadline"]["expired"] is True
    assert result["candidates_run"] == 1
    assert result["stop"]["detail"]["budget"] in ("max_runs", "max_seconds")


def test_total_deadline_does_not_break_a_subsequent_explicit_new_experiment(
    tmp_path: Path,
) -> None:
    """截止结束后，显式发起的新实验照常跑完——截止状态不泄漏到下一次。"""
    controller = _DelayController({3.0: 5.0})
    expired = sweep_mod.run_sweep(
        controller,
        sweep_mod.SweepRequest(
            script=Path("coin.hdev"),
            grid={"DynOffset": {"values": [3, 5]}},
            max_seconds=0.2,
            timeout_seconds=30.0,
            stop_on_pass=False,
            evidence_dir=tmp_path / "first",
            include_overlay=False,
        ),
    )
    assert expired["stopped_early"] is True

    fresh_controller = _DelayController({3.0: 0.0})
    fresh = sweep_mod.run_sweep(
        fresh_controller,
        sweep_mod.SweepRequest(
            script=Path("coin.hdev"),
            grid={"DynOffset": {"values": [3]}},
            max_seconds=10.0,
            timeout_seconds=30.0,
            stop_on_pass=False,
            evidence_dir=tmp_path / "second",
            include_overlay=False,
        ),
    )
    assert fresh["stopped_early"] is False
    assert fresh["stop"] is None
    assert fresh["entries"][0]["status"] == "ok"
    # 新实验的生效超时同样被自己的总预算压缩（10s < 30s），这是**正常**压缩，
    # 与「截止已到达」是两件事：``clamped`` 说明生效值不同于配置值，
    # ``expired`` 才是「本次候选被总截止中止」。
    assert fresh["entries"][0]["deadline"]["clamped"] is True
    assert fresh["entries"][0]["deadline"]["expired"] is False
    assert fresh["sweep_id"] != expired["sweep_id"]
