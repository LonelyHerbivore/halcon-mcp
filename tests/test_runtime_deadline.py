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
        deadline_at: float | None = None,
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
    # ``elapsed_seconds`` 是实测值。精确断言由受控时钟用例负责
    # （``test_total_deadline_is_measured_exactly_with_a_controlled_clock``）；
    # 这里只核对「确实跨过了截止」这一行为事实，不对真实墙钟留模糊余量当结论。
    assert result["budget"]["max_seconds"] == 0.3
    assert cut["deadline"]["expired"] is True


def test_total_budget_takes_precedence_over_run_budget_when_both_apply(
    tmp_path: Path, clock: _FakeClock
) -> None:
    """两个预算同刻满足时按既定优先级归因：总截止优先，且归因唯一。

    ``max_runs`` 只是**候选调度门**：它不得掩盖「运行中的候选已被总截止中止」
    这一事实。这里让候选耗时精确等于总预算，构造同刻到达。
    """
    controller = _ScriptedController(clock)
    # 候选要跑 0.6s，而总预算只剩 0.5s：生效超时被压到 0.5s，必然超时中止。
    controller.run_seconds = 0.6
    request = _request(tmp_path, [3, 5], max_runs=1, max_seconds=0.5)

    result = sweep_mod.run_sweep(controller, request)

    # 候选恰好跑满总预算：条目被总截止中止，stop 归因到总截止（唯一值）。
    assert result["entries"][0]["deadline"]["expired"] is True
    assert result["candidates_run"] == 1
    assert result["stop"]["detail"]["budget"] == "max_seconds"
    assert result["stop"]["detail"]["trigger"] == "deadline_mid_candidate"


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


# ---------------------------------------------------------------------------
# 受控时钟：让「最早到达」与「同刻」可精确断言，不靠放宽边界取绿
# ---------------------------------------------------------------------------


class _FakeClock:
    """可推进的单调时钟替身。

    ``sweep`` 的所有截止算术都经模块级 ``_clock``（默认 ``time.monotonic``）；
    测试把它换成这个对象后，候选「耗时」由假控制器显式推进，断言因此是精确的，
    不需要给真实墙钟留模糊余量。
    """

    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture()
def clock(monkeypatch: pytest.MonkeyPatch) -> _FakeClock:
    fake = _FakeClock()
    monkeypatch.setattr(sweep_mod, "_clock", fake)
    return fake


class _ScriptedController:
    """按脚本推进时钟的假控制器：可选地模拟「准备耗时」与子操作耗时。"""

    def __init__(self, clock: _FakeClock) -> None:
        self.clock = clock
        self.run_kwargs: list[dict[str, Any]] = []
        self.run_calls = 0
        self.experiment_calls: list[str] = []
        self.prep_seconds = 0.0
        self.run_seconds = 0.0
        self.shapes_seconds = 0.0
        self.overlay_seconds = 0.0
        self.timeout_seconds: list[float] = []
        self.deadline_ats: list[float | None] = []
        self.effective_timeouts: list[float] = []
        self.shapes_payload: list[dict[str, Any]] = []
        # 子作业（shapes / overlay）真正收到的绝对截止：只传压缩后的超时不够，
        # 控制器还要在阻塞等待前按同一截止再压一次。
        self.experiment_deadline_ats: list[tuple[str, float | None]] = []
        # 等待结束相对截止的超出量（秒）：模拟「检测到超时之前又过了这么久」。
        self.wait_overshoot = 0.0
        # 模拟第三方 Controller 不回报 ``worker.deadline``：用于验证回落分支的
        # 来源标注（压缩信息缺失时必须可辨）。
        self.omit_worker_deadline = False
        # 模拟「只回报生效值、缺剩余量」的旧 Controller：已知的压缩结果不能丢。
        self.omit_remaining_before_wait = False
        # 模拟 ``ensure_worker`` 早退：控制器根本没拉起 Worker，返回 rejected。
        self.start_error: str | None = None

    def run(self, request: Any, **kwargs: Any) -> dict[str, Any]:
        self.run_calls += 1
        self.run_kwargs.append(kwargs)
        self.timeout_seconds.append(float(request.timeout_seconds))
        self.deadline_ats.append(getattr(request, "deadline_at", None))
        self.clock.advance(self.prep_seconds)
        if self.start_error is not None:
            # 与真实控制器一致：``ensure_worker`` 失败时早退，状态 rejected，
            # 失败原因原样带出，并且**没有**执行任何脚本。
            deadline_at = getattr(request, "deadline_at", None)
            worker: dict[str, Any] = {"start_error": self.start_error, "restarts": 0}
            if deadline_at is not None and not self.omit_worker_deadline:
                remaining = deadline_at - self.clock()
                worker["deadline"] = {
                    "deadline_at_monotonic": round(deadline_at, 3),
                    "remaining_seconds_before_wait": round(remaining, 3),
                    "requested_timeout_seconds": round(float(request.timeout_seconds), 3),
                    "effective_timeout_seconds": round(
                        min(float(request.timeout_seconds), max(remaining, 0.0)), 3
                    ),
                }
            return {
                "run_id": None,
                "status": "rejected",
                "exit_status": None,
                "ok": False,
                "duration_ms": 0.0,
                "worker": worker,
                "halcon_version": None,
                "script": str(request.script),
                "script_sha256": None,
                "executed_script_sha256": None,
                "constants_applied": {},
                "constants_skipped": {},
                "inputs": [],
                "object_refs": {"iconic": list(request.capture_iconic)},
                "variables": {},
                "source_unchanged": None,
                "run_dir": "",
                "failure": {"kind": "invalid_request", "message": self.start_error},
            }
        # 与真实控制器一致：准备之后按**绝对截止**重新算可用时间（见
        # ``RuntimeController._dispatch``），所以准备耗时会吃掉本次运行预算。
        effective = float(request.timeout_seconds)
        deadline_at = getattr(request, "deadline_at", None)
        remaining_before_wait: float | None = None
        if deadline_at is not None:
            # 剩余量与生效超时在同一时刻读出（真实控制器就是这么写的），
            # 不能等跑完再读，否则两个字段说的不是同一个时刻。
            remaining_before_wait = deadline_at - self.clock()
            effective = min(effective, max(remaining_before_wait, 0.0))
        wait_started = self.clock()
        # 真正用于阻塞等待的超时（准备之后重新算过），对应真实控制器
        # ``_dispatch`` 里的 ``effective_timeout``。
        self.effective_timeouts.append(effective)
        # 与真实控制器一致：最多跑到生效超时就结束（真实路径此时杀掉进程树）。
        timed_out = self.run_seconds > effective
        self.clock.advance(min(self.run_seconds, effective))
        # 与真实控制器一致：等待段结束的单调时刻单独给出（``worker.timing``），
        # 检测时延由它与 ``deadline_at`` 相减得到，不用 ``duration_ms`` 反推。
        if timed_out and deadline_at is not None:
            self.clock.advance(self.wait_overshoot)
        wait_ended = self.clock()
        wait_elapsed = min(self.run_seconds, effective) + (
            self.wait_overshoot if (timed_out and deadline_at is not None) else 0.0
        )
        self._n = getattr(self, "_n", 0) + 1
        worker: dict[str, Any] = {
            "timing": {
                "clock": "time.monotonic",
                "wait_started_at_monotonic": wait_started,
                "wait_ended_at_monotonic": wait_ended,
                "wait_elapsed_seconds": round(wait_elapsed, 3),
                "post_wait_ms": 0.0,
            }
        }
        if deadline_at is not None and not self.omit_worker_deadline:
            # 与真实控制器一致：回报**阻塞等待前**重新算过的生效超时、同一时刻的
            # 剩余量，以及配置值。准备耗时正是靠这组数字才能被上层看见
            # （见 ``_dispatch``）。
            worker["deadline"] = {
                "deadline_at_monotonic": round(deadline_at, 3),
                "requested_timeout_seconds": round(float(request.timeout_seconds), 3),
                "effective_timeout_seconds": round(effective, 3),
            }
            if not self.omit_remaining_before_wait:
                worker["deadline"]["remaining_seconds_before_wait"] = round(
                    remaining_before_wait or 0.0, 3
                )
        return {
            "run_id": f"run_scripted_{self._n:03d}",
            "status": "timeout" if timed_out else "ok",
            "exit_status": 124 if timed_out else 0,
            "ok": not timed_out,
            "duration_ms": round(self.run_seconds * 1000, 2),
            "worker": worker,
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
            **({"failure": {"kind": "timeout", "message": "模拟超时"}} if timed_out else {}),
        }

    def experiment(self, action: str, payload: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        self.experiment_calls.append(action)
        self.experiment_deadline_ats.append((action, kwargs.get("deadline_at")))
        if action == "shapes":
            self.clock.advance(self.shapes_seconds)
            return {"ok": True, "count": len(self.shapes_payload), "shapes": self.shapes_payload}
        if action == "overlay":
            self.clock.advance(self.overlay_seconds)
            return {"ok": True, "path": "", "bytes": 0}
        return {"ok": False, "error": {"kind": "not_used", "message": action}}


def _request(tmp_path: Path, values: list[int], **overrides: Any) -> Any:
    options: dict[str, Any] = {
        "script": Path("coin.hdev"),
        "grid": {"DynOffset": {"values": values}},
        "max_seconds": 10.0,
        "timeout_seconds": 30.0,
        "stop_on_pass": False,
        "evidence_dir": tmp_path,
        "include_overlay": False,
    }
    options.update(overrides)
    return sweep_mod.SweepRequest(**options)


def test_total_deadline_is_measured_exactly_with_a_controlled_clock(
    tmp_path: Path, clock: _FakeClock
) -> None:
    """实测经过时间与配置守卫值精确对应，不给模糊余量。"""
    controller = _ScriptedController(clock)
    controller.run_seconds = 0.1
    request = _request(tmp_path, [3, 5], max_seconds=0.3)

    result = sweep_mod.run_sweep(controller, request)

    # 两个候选各 0.1s，总耗时精确 0.2s；配置守卫是 0.3s。
    assert result["budget"]["elapsed_seconds"] == pytest.approx(0.2, abs=1e-6)
    assert result["budget"]["max_seconds"] == 0.3
    assert result["stopped_early"] is False
    assert result["entries"][0]["deadline"]["remaining_seconds_at_start"] == pytest.approx(0.3)


# ---------------------------------------------------------------------------
# 协调者代码核对发现的 3 条路径（尚未运行复现，先用公开入口确认）
# ---------------------------------------------------------------------------


def test_deadline_reached_during_shape_extraction_still_reports_total_budget(
    tmp_path: Path, clock: _FakeClock
) -> None:
    """几何提取阶段到达总截止：结果保留、stop 准确归因，不被 stop_on_pass 掩盖。

    路径 1：``_extract_shapes`` 超时只返回 ``None``，条目 ``deadline.expired``
    已在 ``controller.run`` 之后固定。若最后一个候选的几何/叠加图跨过总截止，
    原实现会得到 ``stop=null``（或错误的 ``passed``），与真实原因不符。
    """
    controller = _ScriptedController(clock)
    controller.run_seconds = 0.1
    controller.shapes_seconds = 5.0
    request = _request(
        tmp_path, [3], max_seconds=0.3, include_overlay=True,
    )

    result = sweep_mod.run_sweep(controller, request)

    entry = result["entries"][0]
    # 执行本身成功，结果保留（不因几何阶段跨截止就把已取得的结果抹掉）。
    assert entry["status"] == "ok"
    assert entry["deadline"]["expired"] is True
    # 原因必须归到总截止，而不是「正常跑完」。
    assert result["stopped_early"] is True
    assert result["stop"]["kind"] == "budget"
    assert result["stop"]["detail"]["budget"] == "max_seconds"
    assert result["stop"]["detail"]["trigger"] == "deadline_mid_candidate"


def test_detection_latency_comes_from_wait_events_not_from_total_duration(
    tmp_path: Path, clock: _FakeClock
) -> None:
    """检测时延用等待事件算，不能被总耗时（含杀树/排空输出）放大。

    ``duration_ms`` 覆盖整个派发过程：等待 + 读结果 + 杀进程树 + 排空 stdout。
    用它减生效超时会把收尾动作算进检测延迟，从而把「250ms 内检测到」误报成超标。
    """
    controller = _ScriptedController(clock)
    controller.run_seconds = 5.0  # 远大于生效超时：总耗时会被拉得很长
    controller.wait_overshoot = 0.05  # 真正多等的只有 50ms
    request = _request(tmp_path, [3, 5], max_seconds=0.5)

    result = sweep_mod.run_sweep(controller, request)

    entry = result["entries"][0]
    detection = entry["deadline"]["detection"]
    assert entry["deadline"]["expired"] is True
    # 检测时延 ≈ 50ms（受控时钟，精确）。
    assert detection["detection_latency_ms"] == pytest.approx(50.0, abs=1e-6)
    assert detection["detection_max_ms"] == sweep_mod.DEADLINE_DETECTION_MAX_MS
    # 用 duration_ms 反推会得到完全不同的（错误的）大值——证明两者不是同一个量。
    wrong = float(entry["duration_ms"]) - float(
        entry["deadline"]["effective_timeout_seconds"]
    ) * 1000.0
    assert wrong > detection["detection_latency_ms"] + 1000.0, (
        f"该用例必须让「用 duration_ms 反推」明显偏大，否则证明不了区分度: {wrong}"
    )
    # 杀树与排空输出单列，不混进检测时延。
    assert detection["post_wait_ms"] == 0.0
    # 等待段本身是「生效超时 + 超出量」= 0.5 + 0.05；检测时延只取后半段。
    assert detection["wait_elapsed_seconds"] == pytest.approx(0.55, abs=1e-6)


def test_deadline_reached_during_overlay_keeps_geometry_and_reports_deadline(
    tmp_path: Path, clock: _FakeClock
) -> None:
    """叠加图阶段到达总截止：几何与判定仍有效，stop 归因总截止。"""
    controller = _ScriptedController(clock)
    controller.run_seconds = 0.1
    controller.shapes_seconds = 0.1
    controller.overlay_seconds = 5.0
    # 有几何才会渲染叠加图（``_run_candidate`` 要求 ``shapes`` 非空）。
    controller.shapes_payload = [
        {"index": 1, "area": 100, "row": 10.0, "column": 10.0,
         "bbox": [5, 5, 15, 15], "runs": [[10, 5, 15]], "reduced": False, "run_count": 1},
    ]
    request = _request(tmp_path, [3], max_seconds=0.3, include_overlay=True)

    result = sweep_mod.run_sweep(controller, request)

    entry = result["entries"][0]
    assert entry["status"] == "ok"
    assert "overlay" in controller.experiment_calls
    assert entry["deadline"]["expired"] is True
    assert entry["deadline"]["phase"] == "overlay"
    assert result["stop"]["detail"]["budget"] == "max_seconds"
    # 子作业同样拿到**同一个**绝对截止：控制器在阻塞等待前会再压一次超时，
    # 只传压缩后的超时会让写 job.json / ensure_worker 的耗时重新获得预算。
    passed = dict(controller.experiment_deadline_ats)
    assert passed.get("shapes") is not None, "几何子作业未收到绝对截止"
    assert passed.get("overlay") is not None, "叠加图子作业未收到绝对截止"
    assert passed["shapes"] == passed["overlay"]


def test_controller_preparation_time_counts_against_the_total_deadline(
    tmp_path: Path, clock: _FakeClock
) -> None:
    """路径 2：准备耗时不得让候选重新获得一份旧的剩余预算。

    ``clamp`` 在 ``controller.run`` 之前计算，而 Controller 的准备（哈希、隔离
    改写、``ensure_worker``）发生在计时开始前。若准备阶段吃掉大半预算，单次超时
    必须按**准备之后**的剩余预算重新压缩。
    """
    controller = _ScriptedController(clock)
    controller.prep_seconds = 0.4  # 准备阶段吃掉 0.4s
    controller.run_seconds = 10.0
    request = _request(tmp_path, [3], max_seconds=0.5, timeout_seconds=30.0)

    sweep_mod.run_sweep(controller, request)

    # 准备后只剩 0.1s：生效超时必须 ≤ 0.1s，不能仍是准备前的 0.5s。
    assert controller.effective_timeouts[0] == pytest.approx(0.1, abs=1e-6)


def test_exhausted_budget_stops_cleanly_without_dispatching_a_new_candidate(
    tmp_path: Path, clock: _FakeClock
) -> None:
    """路径 3：预算已耗尽时准确停止，不派新候选、不误报 rejected/invalid_request。

    原实现里 ``clamp=0`` 会被 ``RunRequest._check_timeout`` 拒绝，把「预算耗尽」
    误报成 ``rejected`` + ``invalid_request``。
    """
    controller = _ScriptedController(clock)
    # 第一个候选跑满总预算；第二个候选开始前预算已耗尽。
    controller.run_seconds = 0.5
    request = _request(tmp_path, [3, 5], max_seconds=0.5)

    result = sweep_mod.run_sweep(controller, request)

    assert controller.run_calls == 1, "预算耗尽后不得再派新候选"
    assert result["candidates_run"] == 1
    assert [item["candidate_index"] for item in result["candidates_not_run"]] == [2]
    statuses = [entry["status"] for entry in result["entries"]]
    assert "rejected" not in statuses, f"预算耗尽被误报成 rejected: {statuses}"
    assert result["stop"]["kind"] == "budget"
    assert result["stop"]["detail"]["budget"] == "max_seconds"
    assert all(item["status"] == "not_run" for item in result["candidates_not_run"])
    assert all(item["reason"] for item in result["candidates_not_run"])


def test_deadline_reached_between_candidates_dispatches_no_candidate(
    tmp_path: Path, clock: _FakeClock
) -> None:
    """预算在第一个候选开始前已耗尽：一个都不派，全部标 not_run 且带原因。

    这是循环顶部那条「候选之间」分支的直接入口。候选内的截止（执行 / 几何 /
    叠加图）走另一条分支并带 ``trigger=deadline_mid_candidate``；两者都以
    ``stop.kind="budget"`` 归因，但条目状态不同：这里没有任何条目。
    """
    controller = _ScriptedController(clock)
    request = _request(tmp_path, [3, 5], max_seconds=0.0)

    result = sweep_mod.run_sweep(controller, request)

    assert controller.run_calls == 0, "预算已耗尽时不得派候选"
    assert result["candidates_run"] == 0
    assert result["entries"] == []
    assert [item["candidate_index"] for item in result["candidates_not_run"]] == [1, 2]
    assert all(item["status"] == "not_run" for item in result["candidates_not_run"])
    assert all(item["reason"] for item in result["candidates_not_run"])
    assert result["stopped_early"] is True
    assert result["stop"]["kind"] == "budget"
    detail = result["stop"]["detail"]
    assert detail["budget"] == "max_seconds"
    # 候选之间的截止不冒充「候选内被中止」。
    assert "trigger" not in detail, f"候选间截止不应带候选内 trigger: {detail}"
    assert result["budget"]["deadline"]["candidates_cut_by_deadline"] == []


class _DriftClock:
    """每读一次前进固定量的时钟：模拟「两次读时钟之间时间真的流逝」。"""

    def __init__(self, start: float, drift: float) -> None:
        self.now = start
        self.drift = drift

    def __call__(self) -> float:
        value = self.now
        self.now += self.drift
        return value

    def advance(self, seconds: float) -> None:
        self.now += seconds


def test_budget_exhausted_between_loop_check_and_dispatch_is_not_reported_as_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """预算在「循环顶部检查之后、真正派发之前」耗尽，不得报成 rejected。

    这是 ``_clamp_to_deadline`` 返回 0 的窄窗口：循环顶部的 ``elapsed >= max_seconds``
    还是假（差一点点），等到候选内部再压一次超时，剩余预算已经是 0。若把 0 原样
    传给 ``RunRequest``，``_check_timeout`` 会以 ``timeout_seconds 必须 > 0`` 拒绝，
    于是「预算耗尽」被记成 ``status="rejected"`` + ``invalid_request``——既丢掉了
    总截止归因，也让用户以为是自己参数写错。
    """
    monkeypatch.setattr(sweep_mod, "_clock", _DriftClock(1000.0, 0.4))
    controller = _ScriptedController(_FakeClock())
    request = _request(tmp_path, [3, 5], max_seconds=0.5)

    result = sweep_mod.run_sweep(controller, request)

    statuses = [entry.get("status") for entry in result["entries"]]
    assert "rejected" not in statuses, f"预算耗尽被误报成 rejected: {result['entries']}"
    assert controller.run_calls == 0, "预算已耗尽时不得派候选"
    assert [item["candidate_index"] for item in result["candidates_not_run"]] == [1, 2]
    assert all(item["reason"] for item in result["candidates_not_run"])
    assert result["stop"]["kind"] == "budget"
    assert result["stop"]["detail"]["budget"] == "max_seconds"


def test_candidate_starting_with_zero_remaining_budget_is_reported_as_deadline_cut(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """更窄的窗口：派发前检查通过，但候选真正开始时剩余预算已是 0。

    这时请求仍然被派了出去（时钟在两次读取之间走完了预算）。它必须被如实记成
    「被总截止中止」，而不是 ``rejected`` / ``invalid_request``；``RunRequest``
    也不该收到 0 秒超时。
    """
    monkeypatch.setattr(sweep_mod, "_clock", _DriftClock(1000.0, 0.2))
    controller = _ScriptedController(_FakeClock())
    # 候选本身要跑很久：它必然在生效超时（1ms 下界）处被中止。
    controller.run_seconds = 5.0
    request = _request(tmp_path, [3, 5], max_seconds=0.5)

    result = sweep_mod.run_sweep(controller, request)

    statuses = [entry.get("status") for entry in result["entries"]]
    assert "rejected" not in statuses, f"预算耗尽被误报成 rejected: {result['entries']}"
    assert controller.run_calls == 1, "该候选确实被派发，不能凭空消失"
    entry = result["entries"][0]
    # 必须归因到总截止，且请求里的超时恒为正。
    assert entry["status"] == "timeout"
    assert entry["deadline"]["expired"] is True
    assert entry["deadline"]["phase"] == "candidate_run"
    assert controller.timeout_seconds[0] > 0
    assert result["stop"]["kind"] == "budget"
    assert result["stop"]["detail"]["budget"] == "max_seconds"
    assert result["stop"]["detail"]["trigger"] == "deadline_mid_candidate"
    assert result["candidates_not_run"][0]["candidate_index"] == 2


# ---------------------------------------------------------------------------
# 双轴审查发现（Standards B3/M1–M5、Spec F2/F3/F5/F6）
# ---------------------------------------------------------------------------


def test_preparation_time_that_exhausts_the_budget_is_reported_as_total_deadline(
    tmp_path: Path, clock: _FakeClock
) -> None:
    """准备阶段吃掉预算后，真正约束运行的是控制器重算的生效超时。

    派发时还剩 30s（== 配置超时，看起来没被压缩），但准备花了 20s，控制器在阻塞
    等待前把超时压到 10s 并按总截止中止。原实现只看派发前的值，会报
    ``clamped=false``/``expired=false``，把总截止记成用户自己的单次超时。
    """
    controller = _ScriptedController(clock)
    controller.prep_seconds = 20.0
    controller.run_seconds = 60.0
    request = _request(tmp_path, [3], max_seconds=40.0, timeout_seconds=30.0)

    result = sweep_mod.run_sweep(controller, request)

    entry = result["entries"][0]
    assert entry["status"] == "timeout"
    assert entry["deadline"]["expired"] is True, entry["deadline"]
    assert entry["deadline"]["phase"] == "candidate_run"
    # 披露的生效值是控制器真正用于等待的那个数（40 − 20 = 20），不是派发前的 30。
    assert entry["deadline"]["effective_timeout_seconds"] == pytest.approx(20.0, abs=1e-6)
    assert entry["deadline"]["clamped"] is True
    assert result["stop"]["detail"]["budget"] == "max_seconds"
    assert result["stop"]["detail"]["trigger"] == "deadline_mid_candidate"


def test_time_budget_wins_when_both_budgets_are_satisfied_at_the_same_moment(
    tmp_path: Path, clock: _FakeClock
) -> None:
    """``max_runs`` 与 ``max_seconds`` 同刻满足时归因总截止（§5.2 明文优先级）。

    实现若先判 ``max_runs``，同刻到达就会漂移到 ``max_runs``，调用方分不清是
    「时间用完了」还是「候选数用完了」。
    """
    controller = _ScriptedController(clock)
    # 候选跑 0.5s，恰好等于总预算：完成后 elapsed == max_seconds == 0.5，
    # 同时 len(entries) == max_runs == 1。
    controller.run_seconds = 0.5
    request = _request(tmp_path, [3, 5], max_runs=1, max_seconds=0.5)

    result = sweep_mod.run_sweep(controller, request)

    assert result["candidates_run"] == 1
    assert result["stopped_early"] is True
    assert result["stop"]["detail"]["budget"] == "max_seconds", result["stop"]
    assert result["stop"]["detail"]["limit"] == 0.5


def test_detection_block_only_appears_for_candidates_cut_by_the_total_deadline(
    tmp_path: Path, clock: _FakeClock
) -> None:
    """正常跑完的候选不出现 ``detection``：否则时延会是负值，被误读成「提前检测」。

    真实证据里出现过 −118578 ms：候选正常完成，但 ``wait_ended`` 早于
    ``deadline_at`` 很多。字段名写着「检测时延」却是负数，消费者必然误判。
    """
    controller = _ScriptedController(clock)
    controller.run_seconds = 0.1
    request = _request(tmp_path, [3], max_seconds=10.0, timeout_seconds=30.0)

    result = sweep_mod.run_sweep(controller, request)

    entry = result["entries"][0]
    assert entry["status"] == "ok"
    assert entry["deadline"]["expired"] is False
    assert "detection" not in entry["deadline"], (
        f"正常完成的候选不该带 detection 块: {entry['deadline']}"
    )


def test_remaining_seconds_never_goes_negative_and_overdraft_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``remaining_seconds_at_start`` 与 ``effective_timeout_seconds`` 必须同源同刻。

    预算已透支时把负数塞进「剩余」字段，会与同一块里的生效值互相矛盾；剩余按 0
    报，透支量另记 ``remaining_overdraft_seconds``。两个字段都必须取自控制器
    阻塞等待前的那一次读数（本用例里 sweep 与控制器共用同一个漂移时钟）。
    """
    # 同一个漂移时钟既给 sweep 也给控制器：两边读到的时间必须同源，否则
    # 「控制器阻塞等待前的剩余」和「sweep 的绝对截止」不在一个坐标系里。
    drift = _DriftClock(1000.0, 0.2)
    monkeypatch.setattr(sweep_mod, "_clock", drift)
    controller = _ScriptedController(drift)
    controller.run_seconds = 5.0
    request = _request(tmp_path, [3], max_seconds=0.5)

    result = sweep_mod.run_sweep(controller, request)

    deadline = result["entries"][0]["deadline"]
    assert deadline["remaining_seconds_at_start"] == 0.0, deadline
    assert deadline["remaining_overdraft_seconds"] > 0.0, deadline
    # 剩余与生效值同源：透支时两者都是 0，不再出现「还剩 20s 却只能跑 0s」。
    assert deadline["effective_timeout_seconds"] == 0.0, deadline
    assert deadline["effective_source"] == "controller", deadline


def test_fallback_without_controller_deadline_is_marked_as_dispatch_sourced(
    tmp_path: Path, clock: _FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """控制器不回报 ``worker.deadline`` 时，条目必须标明这组数字来自派发前。

    回落分支只能拿到派发前的剩余与生效值（不含准备阶段的消耗）。若不加来源
    标记，读者无法区分「确实没被压缩」与「压缩信息缺失」，也就没法判断这条
    超时归因是否可信。
    """
    controller = _ScriptedController(clock)
    controller.run_seconds = 60.0
    controller.omit_worker_deadline = True
    request = _request(tmp_path, [3], max_seconds=10.0, timeout_seconds=30.0)

    result = sweep_mod.run_sweep(controller, request)

    deadline = result["entries"][0]["deadline"]
    assert deadline["effective_source"] == "dispatch", deadline
    # 派发前剩余 10s < 30s 配置超时，因此仍按总截止归因（不是「没被压缩」）。
    assert deadline["clamped"] is True, deadline
    assert deadline["expired"] is True, deadline
    assert deadline["effective_timeout_seconds"] == pytest.approx(10.0, abs=1e-3)


def test_detection_latency_is_withheld_when_the_deadline_passed_during_preparation(
    tmp_path: Path, clock: _FakeClock
) -> None:
    """准备阶段就吃穿预算时，不披露一个看着像违规的检测时延。

    这种情形的 ``wait_ended − deadline_at`` 量到的是准备超出的那段时间（实测
    可达 3050 ms），与 250 ms 上限不可比。标 ``detection_phase=preparation``
    并把时延置 null，同时给出 ``wait_started_at_monotonic`` 让消费者自证。
    """
    controller = _ScriptedController(clock)
    controller.prep_seconds = 25.0
    controller.run_seconds = 1.0
    request = _request(tmp_path, [3], max_seconds=20.0, timeout_seconds=30.0)

    result = sweep_mod.run_sweep(controller, request)

    detection = result["entries"][0]["deadline"]["detection"]
    assert detection["detection_phase"] == "preparation", detection
    assert detection["detection_latency_ms"] is None, detection
    assert detection["wait_started_at_monotonic"] is not None, detection
    assert detection["wait_started_at_monotonic"] >= detection["deadline_at_monotonic"]


def test_rejected_candidate_keeps_the_same_entry_shape(
    tmp_path: Path, clock: _FakeClock
) -> None:
    """被拒绝的候选同样给出与正常条目同形的 ``deadline`` 块。

    用真实拒绝路径构造：常量名不是合法标识符会让 ``RunRequest`` 抛
    ``ContractError``，该候选进 ``rejected`` 行。值必须是 dict（不是 None）——
    下游按 dict 读，给 None 会让循环内判断、历史摘要与消费者各自崩一次。
    """
    controller = _ScriptedController(clock)
    request = _request(tmp_path, [3], base_constants={"not an identifier": 1})

    result = sweep_mod.run_sweep(controller, request)

    entry = result["entries"][0]
    assert entry["status"] == "rejected", entry
    deadline = entry.get("deadline")
    assert isinstance(deadline, dict), f"拒绝的候选也要有同形 deadline 块: {deadline}"
    assert deadline["expired"] is False
    assert deadline["kind"] == "total_budget"


def test_start_failure_after_budget_exhausted_is_attributed_to_the_deadline(
    tmp_path: Path, clock: _FakeClock
) -> None:
    """拉起 Worker 前预算就耗尽：保留启动失败原因，同时明确总截止已到。

    单候选批次最容易漏：``ensure_worker`` 早退让条目变成 ``rejected``，若只看条目
    状态就会报「参数非法」，而真相是总预算在准备阶段就花完了。要求同时满足：
    启动失败原因仍在、非截止语义未被改写、条目明确 ``expired=true`` 且
    ``phase=preparation``、批次级 ``stop.kind=budget``。不伪造执行，也不谎称杀过树。
    """
    controller = _ScriptedController(clock)
    controller.prep_seconds = 25.0  # 准备阶段直接越过 max_seconds=20
    controller.start_error = "运行环境不可用：HALCON 绑定缺失"

    request = _request(tmp_path, [3], max_seconds=20.0, timeout_seconds=30.0)

    result = sweep_mod.run_sweep(controller, request)

    entry = result["entries"][0]
    # 原启动失败原因必须保留，且仍是 rejected（不伪造成 timeout / 不伪造执行）。
    assert entry["status"] == "rejected", entry
    assert entry["error"]["kind"] == "invalid_request", entry
    assert "HALCON 绑定缺失" in entry["error"]["message"], entry
    assert entry.get("run_id") in (None, ""), entry
    # 但截止事实要明确：已到、阶段是准备、透支量可读。
    deadline = entry["deadline"]
    assert deadline["expired"] is True, deadline
    assert deadline["phase"] == "preparation", deadline
    assert deadline["remaining_seconds_at_start"] == 0.0, deadline
    assert deadline["remaining_overdraft_seconds"] == pytest.approx(5.0, abs=1e-3), deadline
    # 批次级归因：单候选也要有 stop，不能整批 status=ok / stopped_early=false。
    assert result["stopped_early"] is True, result.get("stop")
    assert result["stop"]["kind"] == "budget", result.get("stop")
    assert result["stop"]["detail"]["budget"] == "max_seconds", result["stop"]
    assert result["stop"]["detail"]["trigger"] == "deadline_during_preparation", result["stop"]
    assert result["budget"]["deadline"]["deadline_reached"] is True
    # 没有执行、没有杀树：不得出现任何 Worker 运行证据。
    assert result["budget"]["deadline"]["candidates_cut_by_deadline"] == [1]


def test_effective_timeout_is_kept_when_the_controller_omits_remaining(
    tmp_path: Path, clock: _FakeClock
) -> None:
    """旧 Controller 只回报生效值、缺剩余量时，已拿到的压缩结果不能丢。

    原实现要求两个字段同时存在，缺一个就整体退回派发前的值——控制器明明已经
    把超时压到 20s，条目却报 ``clamped=false``、``remaining=40``，并把这组错值
    带进历史读取。这里要求：生效值取控制器回报值，剩余量标为未知，来源写明。
    """
    controller = _ScriptedController(clock)
    controller.prep_seconds = 20.0
    controller.run_seconds = 60.0
    controller.omit_remaining_before_wait = True
    request = _request(tmp_path, [3], max_seconds=40.0, timeout_seconds=30.0)

    result = sweep_mod.run_sweep(controller, request)

    entry = result["entries"][0]
    deadline = entry["deadline"]
    # 控制器已把生效超时压到 40 − 20 = 20；这个已知值必须保留。
    assert deadline["effective_timeout_seconds"] == pytest.approx(20.0, abs=1e-3), deadline
    assert deadline["clamped"] is True, deadline
    assert deadline["expired"] is True, deadline
    assert deadline["phase"] == "candidate_run", deadline
    # 剩余量确实不知道：不报一个假的「还剩 40s」，明确标未知。
    assert deadline["remaining_seconds_at_start"] is None, deadline
    assert deadline["effective_source"] == "controller_partial", deadline
    assert deadline["remaining_source"] == "unknown", deadline
    # 归因正确：不能因为剩余未知就退回「用户单次超时」。
    assert result["stop"]["detail"]["trigger"] == "deadline_mid_candidate", result["stop"]


def test_partial_controller_deadline_survives_the_history_readback(
    tmp_path: Path, clock: _FakeClock
) -> None:
    """历史读取入口要保留「剩余量未知」这一事实，不能退回一个假数字。

    ``get_experiment_status(include_history=true)`` 读的是归属记录里的结果摘要，
    它按白名单精简条目级 ``deadline``。白名单漏掉 ``remaining_source`` 时，
    历史里的 ``remaining_seconds_at_start=null`` 与「旧记录根本没这个字段」
    无法区分，读者会把未知读成 0。这里从公开 sweep 一路读到摘要，验证新字段
    与 ``null`` 都原样留下。
    """
    from halcon_mcp.server.runtime_mcp_server import _result_summary

    controller = _ScriptedController(clock)
    controller.prep_seconds = 20.0
    controller.run_seconds = 60.0
    controller.omit_remaining_before_wait = True
    request = _request(tmp_path, [3], max_seconds=40.0, timeout_seconds=30.0)

    result = sweep_mod.run_sweep(controller, request)
    summary = _result_summary(result)

    persisted = summary["entries"][0]["deadline"]
    assert persisted["effective_timeout_seconds"] == pytest.approx(20.0, abs=1e-3)
    assert persisted["effective_source"] == "controller_partial", persisted
    assert persisted["remaining_source"] == "unknown", persisted
    assert persisted["remaining_seconds_at_start"] is None, persisted
    assert persisted["expired"] is True, persisted
    assert persisted["phase"] == "candidate_run", persisted
    # 整批级证据同样原样带出（含准备阶段归因所需的 trigger）。
    assert summary["stop"]["detail"]["trigger"] == "deadline_mid_candidate"
    assert summary["budget"]["deadline"]["candidates_cut_by_deadline"] == [1]


def test_preparation_deadline_survives_the_history_readback(
    tmp_path: Path, clock: _FakeClock
) -> None:
    """启动失败 + 准备阶段越过截止：历史读取仍能分辨「为什么这条是 rejected」。"""
    from halcon_mcp.server.runtime_mcp_server import _result_summary

    controller = _ScriptedController(clock)
    controller.prep_seconds = 25.0
    controller.start_error = "运行环境不可用：HALCON 绑定缺失"
    request = _request(tmp_path, [3], max_seconds=20.0, timeout_seconds=30.0)

    result = sweep_mod.run_sweep(controller, request)
    summary = _result_summary(result)

    entry = summary["entries"][0]
    assert entry["status"] == "rejected"
    persisted = entry["deadline"]
    assert persisted["expired"] is True, persisted
    assert persisted["phase"] == "preparation", persisted
    assert persisted["remaining_seconds_at_start"] == 0.0, persisted
    assert persisted["remaining_overdraft_seconds"] == pytest.approx(5.0, abs=1e-3)
    assert summary["stop"]["detail"]["trigger"] == "deadline_during_preparation"
    assert summary["stop"]["detail"]["phase"] == "preparation"


def test_overlay_deadline_uses_the_existing_timeout_kind(
    tmp_path: Path, clock: _FakeClock
) -> None:
    """叠加图因总截止被跳过时，``error.kind`` 用既有 ``timeout``，不新造取值。"""
    from halcon_mcp.runtime.contract import KIND_TIMEOUT

    controller = _ScriptedController(clock)
    controller.run_seconds = 0.1
    controller.shapes_seconds = 0.1
    # 几何取完时预算恰好耗尽：叠加图还没开始就该被总截止拦下。
    controller.shapes_payload = [
        {"index": 1, "area": 100, "row": 10.0, "column": 10.0,
         "bbox": [5, 5, 15, 15], "runs": [[10, 5, 15]], "reduced": False, "run_count": 1},
    ]
    request = _request(tmp_path, [3], max_seconds=0.2, include_overlay=True)

    result = sweep_mod.run_sweep(controller, request)

    overlay = result["entries"][0].get("overlay") or {}
    error = overlay.get("error") or {}
    assert error.get("kind") == KIND_TIMEOUT, overlay
    assert overlay.get("skipped") == "total_budget"
