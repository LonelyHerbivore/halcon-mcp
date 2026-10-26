"""M12：实验契约与编排的纯逻辑单测（不需要 HALCON 绑定）。

覆盖四类事实：

1. **游程几何可离线复算**：面积/质心/IoU 用纯 Python 复算，且「降级」时明确标
   ``approx``，不把近似当精确；
2. **数量不是正确性**（T12-2）：构造「误拆分 + 漏检」得到与 Golden 相同的
   16 个对象，``diff_shapes`` 必须归因为 split + missed，``evaluate_against_golden``
   必须判 ``geometry_failed``，``compare_runs`` 必须把它列进 ``count_only_trap``；
3. **网格与预算是显式的**（T12-1）：笛卡尔积顺序稳定、超预算的候选标 ``not_run``
   而不是悄悄丢掉；
4. **无 Golden 不称最优**（计划 §M12 第 4 条）：``selection_basis=exploration``。

真实 HALCON 部分在 ``tests/test_runtime_experiment_halcon.py``。
"""

from __future__ import annotations

import csv
import dataclasses
import io
import json
from pathlib import Path
from typing import Any

import pytest

from halcon_mcp.runtime import contract
from halcon_mcp.runtime import experiment_contract as ec
from halcon_mcp.runtime import sweep as sweep_mod

# ---------------------------------------------------------------------------
# 构造工具：用整数格子搭 Region（与 HALCON 的 RLE 语义一致）
# ---------------------------------------------------------------------------


def _disk_runs(row: float, column: float, radius: float) -> list[list[int]]:
    """在整数网格上生成一个实心圆的游程（按行扫描，闭区间）。"""
    runs: list[list[int]] = []
    r_int = int(radius)
    for dr in range(-r_int, r_int + 1):
        limit = int((radius**2 - dr**2) ** 0.5)
        center_row = int(round(row)) + dr
        left = int(round(column)) - limit
        right = int(round(column)) + limit
        if right >= left:
            runs.append([center_row, left, right])
    return runs


def _shape(index: int, row: float, column: float, radius: float = 10.0) -> ec.Shape:
    return ec.shape_from_runs(index, _disk_runs(row, column, radius))


def _ring(index: int, row: float, column: float, radius: float = 10.0) -> ec.Shape:
    """只有边界像素的环（面积远小于同半径实心圆），用于模拟「误拆分」。"""
    runs: list[list[int]] = []
    r_int = int(radius)
    for dr in range(-r_int, r_int + 1):
        limit = int((radius**2 - dr**2) ** 0.5)
        center_row = int(round(row)) + dr
        if abs(dr) >= r_int - 1:
            runs.append([center_row, int(round(column)) - limit, int(round(column)) + limit])
        else:
            runs.append([center_row, int(round(column)) - limit, int(round(column)) - limit])
            if limit:
                runs.append([center_row, int(round(column)) + limit, int(round(column)) + limit])
    return ec.shape_from_runs(index, runs)


# ---------------------------------------------------------------------------
# 1. 游程几何
# ---------------------------------------------------------------------------


def test_rle_area_and_centroid_match_hand_computation() -> None:
    shape = ec.shape_from_runs(1, [[10, 20, 24], [11, 20, 29]])
    assert shape.area == 5 + 10
    # 行质心 = (10*5 + 11*10)/15
    assert shape.row == pytest.approx((10 * 5 + 11 * 10) / 15)
    # 列质心 = (22*5 + 24.5*10)/15
    assert shape.column == pytest.approx((22 * 5 + 24.5 * 10) / 15)
    assert shape.bbox == (10, 20, 29 if False else 29, 29) or shape.bbox == (10, 20, 11, 29)


def test_rle_bbox_is_tight() -> None:
    shape = ec.shape_from_runs(1, [[10, 20, 24], [11, 19, 22]])
    assert shape.bbox == (10, 19, 11, 24)


def test_rle_intersection_matches_set_semantics() -> None:
    left = [(0, 0, 4), (0, 10, 12), (1, 3, 5)]
    right = [(0, 2, 11), (1, 0, 4)]
    # 行 0：[0,4]∩[2,11]=3、[10,12]∩[2,11]=2；行 1：[3,5]∩[0,4]=2 → 7
    assert ec.rle_intersection_area(left, right) == 7
    # 精确值与 HALCON intersection+union2 的面积口径一致（本机实测见 M12 报告）。
    a = ec.shape_from_runs(1, left)
    b = ec.shape_from_runs(2, right)
    overlap = ec.shape_overlap(a, b)
    assert overlap.approx is False
    assert overlap.intersection == pytest.approx(7)
    assert overlap.union == pytest.approx(a.area + b.area - 7)


def test_overlap_is_symmetric_and_bounded() -> None:
    a = _shape(1, 50, 50)
    b = _shape(2, 50, 50)
    same = ec.shape_overlap(a, b)
    swapped = ec.shape_overlap(b, a)
    assert same.iou == pytest.approx(swapped.iou)
    assert same.iou == pytest.approx(1.0, abs=1e-6)
    far = ec.shape_overlap(a, _shape(3, 200, 200))
    assert far.iou == 0.0


def test_reduced_shape_falls_back_to_circle_approximation() -> None:
    full = _shape(1, 50, 50)
    reduced = ec.Shape(
        index=2, area=full.area, row=full.row, column=full.column,
        bbox=full.bbox, runs=None, reduced=True,
    )
    overlap = ec.shape_overlap(full, reduced)
    assert overlap.approx is True
    assert 0.9 < overlap.iou <= 1.0


def test_shape_from_payload_roundtrips_runs() -> None:
    original = _shape(7, 120.5, 33.25, radius=12)
    payload = original.as_dict(include_runs=True)
    restored = ec.shapes_from_payload([payload])[0]
    assert restored.index == original.index
    assert restored.area == original.area
    assert restored.row == pytest.approx(original.row)
    assert restored.runs == original.runs
    assert restored.reduced is False


def test_empty_region_is_rejected() -> None:
    with pytest.raises(ec.ExperimentError):
        ec.shape_from_runs(1, [])


# ---------------------------------------------------------------------------
# 2. 数量不是正确性（T12-2 的纯逻辑部分）
# ---------------------------------------------------------------------------


def _coin_field(count: int = 16) -> list[ec.Shape]:
    """构造 16 个互不重叠的「硬币」：4 行 × 4 列，间距 40 px。"""
    shapes: list[ec.Shape] = []
    index = 1
    for row in range(4):
        for column in range(4):
            shapes.append(_shape(index, 60 + row * 40, 60 + column * 40))
            index += 1
    return shapes


def test_identical_detection_passes() -> None:
    golden = ec.Golden(
        shapes=tuple(_coin_field()),
        verified=True,
        verified_by="test",
        purpose=ec.GOLDEN_PURPOSE_MECHANISM,
    )
    metrics = ec.RunMetrics(status="ok", count=16, shapes=tuple(_coin_field()))
    verdict = ec.evaluate_against_golden(metrics, golden)
    assert verdict.verdict == ec.VERDICT_PASS
    assert verdict.diff is not None
    assert verdict.diff.counts[ec.DIFF_MATCHED] == 16
    assert verdict.diff.error_count == 0


def test_split_plus_missed_with_same_count_fails() -> None:
    """**核心用例**：一个误拆分 + 一个漏检，数量仍是 16，必须判失败。"""
    golden = _coin_field()
    predicted: list[ec.Shape] = []
    # 第 1 枚拆成左右两半（合起来覆盖原来的一枚，因此数量 +1）
    target = golden[0]
    half = (target.bbox[3] - target.bbox[1]) // 2 + target.bbox[1]
    left_runs = [
        [row, begin, min(end, half)] for row, begin, end in (target.runs or ())
    ]
    right_runs = [
        [row, max(begin, half + 1), end] for row, begin, end in (target.runs or ())
        if end >= half + 1
    ]
    predicted.append(ec.shape_from_runs(1, [run for run in left_runs if run[2] >= run[1]]))
    predicted.append(ec.shape_from_runs(2, [run for run in right_runs if run[2] >= run[1]]))
    # 第 2..16 枚里跳过一枚（漏检），于是总数仍是 16
    for offset, shape in enumerate(golden[2:], start=3):
        predicted.append(
            ec.shape_from_runs(offset, shape.runs or ())
        )
    assert len(golden) == 16
    assert len(predicted) == 16  # 数量完全相同

    golden_obj = ec.Golden(
        shapes=tuple(golden),
        verified=True,
        verified_by="test",
        purpose=ec.GOLDEN_PURPOSE_MECHANISM,
    )
    metrics = ec.RunMetrics(status="ok", count=16, shapes=tuple(predicted))
    verdict = ec.evaluate_against_golden(metrics, golden_obj)

    assert verdict.verdict == ec.VERDICT_GEOMETRY_FAILED
    assert verdict.passed is False
    assert verdict.diff is not None
    counts = verdict.diff.counts
    assert counts[ec.DIFF_SPLIT] >= 1, counts
    assert counts[ec.DIFF_MISSED] >= 1, counts
    assert verdict.as_dict()["count_matches"] is True  # 数量确实相同
    assert "数量相同也不能判通过" in verdict.reason


def test_merged_pair_with_same_count_fails() -> None:
    """粘连：两枚并成一枚、另一处多出一个假阳性，总数仍 16。"""
    golden = _coin_field()
    first, second = golden[0], golden[1]
    merged_runs = list(first.runs or ()) + list(second.runs or ())
    predicted = [ec.shape_from_runs(1, merged_runs)]
    for offset, shape in enumerate(golden[2:], start=2):
        predicted.append(ec.shape_from_runs(offset, shape.runs or ()))
    # 用假阳性补足数量
    predicted.append(_shape(16, 260, 260))
    assert len(predicted) == 16

    diff = ec.diff_shapes(predicted, golden)
    assert diff.counts[ec.DIFF_MERGED] >= 1
    assert diff.counts[ec.DIFF_FALSE_POSITIVE] >= 1
    assert diff.error_count > 0


def test_shifted_coin_is_not_a_match() -> None:
    golden = _coin_field()
    predicted = [
        ec.shape_from_runs(index, shape.runs or ()) for index, shape in enumerate(golden, 1)
    ]
    # 把第 3 枚整体平移 12 px：IoU 仍可能 > 0.5，但中心距离超过容差
    shifted_source = golden[2]
    shifted_runs = [[row, begin + 12, end + 12] for row, begin, end in (shifted_source.runs or ())]
    predicted[2] = ec.shape_from_runs(3, shifted_runs)
    diff = ec.diff_shapes(predicted, golden, center_tolerance=3.0)
    # 位移项要么被归为 shifted，要么直接退出匹配；两者都不能算 matched
    assert diff.counts[ec.DIFF_SHIFTED] >= 1 or diff.counts[ec.DIFF_MATCHED] < 16
    assert diff.error_count >= 1


def test_shifted_pair_is_not_counted_twice() -> None:
    """一处位移只记一次：不能同时计入 shifted + false_positive + missed。

    这是独立验收 §7.2-3 指出的重复计数问题：``shifted`` 的配对曾被退回池子后
    又进了 fp/missed，一处缺陷记 3 项，把 ``error_count`` 与 CSV 计数夸大。
    """
    golden = _coin_field()
    predicted = [
        ec.shape_from_runs(index, shape.runs or ()) for index, shape in enumerate(golden, 1)
    ]
    source = golden[2]
    # 平移 4 px：半径 10 的圆盘 IoU≈0.60（仍会被配对），但中心距离 4 > 容差 3
    predicted[2] = ec.shape_from_runs(
        3, [[row, begin + 4, end + 4] for row, begin, end in (source.runs or ())]
    )
    diff = ec.diff_shapes(predicted, golden, center_tolerance=3.0)
    counts = diff.counts
    assert counts[ec.DIFF_SHIFTED] == 1, counts
    assert counts[ec.DIFF_FALSE_POSITIVE] == 0, counts
    assert counts[ec.DIFF_MISSED] == 0, counts
    assert counts[ec.DIFF_MATCHED] == 15, counts
    # 一处缺陷 ⇒ 恰好 1 个 error（而不是 3 个）
    assert diff.error_count == 1, counts
    # 位移对象仍被点名，且能被定位到具体 golden
    assert diff.shifted[0]["index"] == 3
    assert diff.shifted[0]["golden_index"] == 3


def test_false_positive_only_fails() -> None:
    golden = _coin_field()
    predicted = [
        ec.shape_from_runs(index, shape.runs or ()) for index, shape in enumerate(golden, 1)
    ]
    predicted.append(_shape(17, 280, 280))  # 多出来的假阳性，数量变成 17
    diff = ec.diff_shapes(predicted, golden)
    assert diff.counts[ec.DIFF_MATCHED] == 16
    assert diff.counts[ec.DIFF_FALSE_POSITIVE] == 1


def test_diff_is_deterministic_for_identical_input() -> None:
    golden = _coin_field()
    predicted = [
        ec.shape_from_runs(index, shape.runs or ()) for index, shape in enumerate(golden, 1)
    ]
    first = ec.diff_shapes(predicted, golden).as_dict()
    second = ec.diff_shapes(list(reversed(predicted)), golden).as_dict()
    # 索引是 Shape 的一部分，反转输入顺序不改变匹配结果
    assert first["counts"] == second["counts"]
    assert first["mean_iou"] == second["mean_iou"]


def test_unverified_golden_keeps_exploration_basis() -> None:
    golden = ec.Golden(shapes=tuple(_coin_field()), verified=False)
    metrics = ec.RunMetrics(status="ok", count=16, shapes=tuple(_coin_field()))
    verdict = ec.evaluate_against_golden(metrics, golden)
    assert verdict.verdict == ec.VERDICT_NOT_EVALUATED
    assert verdict.selection_basis == ec.SELECTION_EXPLORATION
    assert "verified" in verdict.reason


def test_missing_golden_is_exploration() -> None:
    metrics = ec.RunMetrics(status="ok", count=5, shapes=tuple(_coin_field(4)))
    verdict = ec.evaluate_against_golden(metrics, None)
    assert verdict.verdict == ec.VERDICT_NOT_EVALUATED
    assert verdict.selection_basis == ec.SELECTION_EXPLORATION
    assert verdict.as_dict()["count_matches"] is None


# ---------------------------------------------------------------------------
# 3. 网格与预算
# ---------------------------------------------------------------------------


def test_grid_values_and_range_expand_deterministically() -> None:
    specs = ec.parse_grid(
        {
            "DynOffset": {"start": 3, "stop": 7, "step": 1, "integer": True},
            "MinCircularity": {"values": [0.7, 0.5]},
        }
    )
    combos = ec.expand_grid(specs)
    assert [combo["DynOffset"] for combo in combos] == [3, 3, 4, 4, 5, 5, 6, 6, 7, 7]
    assert [combo["MinCircularity"] for combo in combos] == [0.7, 0.5] * 5
    # 同样输入展开两次必须完全一致（可复现）
    assert ec.expand_grid(ec.parse_grid({
        "DynOffset": {"start": 3, "stop": 7, "step": 1, "integer": True},
        "MinCircularity": {"values": [0.7, 0.5]},
    })) == combos


def test_grid_rejects_unknown_fields_and_bad_ranges() -> None:
    for bad in (
        {"a": {"values": [1], "extra": 2}},
        {"a": {"start": 5, "stop": 1, "step": 1}},
        {"a": {"start": 1, "stop": 5, "step": 0}},
        {"a": {"values": []}},
        {"a": [1, 2, 3]},
        {},
    ):
        with pytest.raises(ec.ExperimentError):
            ec.parse_grid(bad)


def test_grid_rejects_oversized_cartesian_product() -> None:
    grid = {f"p{index}": {"values": [1, 2, 3, 4]} for index in range(5)}
    specs = ec.parse_grid(grid)
    with pytest.raises(ec.ExperimentError):
        ec.expand_grid(specs)


# ---------------------------------------------------------------------------
# 假控制器：模拟真实 Controller 的 run + experiment 语义
# ---------------------------------------------------------------------------


class _FakeController:
    """按常量返回预先编排的结果；记录全部请求，便于断言「历史不丢」。"""

    def __init__(self, plan: dict[float, dict[str, Any]]) -> None:
        self.plan = plan
        self.run_requests: list[Any] = []
        self.experiment_calls: list[tuple[str, str]] = []
        self._counter = 0

    def run(self, request: Any, *, cancel_event: Any = None) -> dict[str, Any]:
        self.run_requests.append(request)
        self._counter += 1
        offset = request.constants.get("DynOffset")
        plan = self.plan.get(offset, {"status": "failed"})
        run_id = f"run_fake_{self._counter:03d}"
        result: dict[str, Any] = {
            "run_id": run_id,
            "status": plan.get("status", "ok"),
            "exit_status": 0 if plan.get("status", "ok") == "ok" else 1,
            "ok": plan.get("status", "ok") == "ok",
            "duration_ms": 12.5,
            "halcon_version": "24.11.1.0",
            "script": str(request.script),
            "script_sha256": "a" * 64,
            "executed_script_sha256": "b" * 64,
            "constants_applied": {key: {"new_literal": str(value)}
                                  for key, value in request.constants.items()},
            "constants_skipped": {},
            "inputs": [_bound_input("c" * 64)],
            "object_refs": {"iconic": list(request.capture_iconic)},
            "variables": {},
            "source_unchanged": True,
            "run_dir": str(Path("tmp") / "runs" / run_id),
        }
        if "count" in plan:
            result["variables"] = {
                "CoinCount": {"items": [plan["count"]], "length": 1},
                "Area": {"items": plan.get("areas", []), "length": len(plan.get("areas", []))},
                "Row": {"items": plan.get("rows", []), "length": len(plan.get("rows", []))},
                "Column": {
                    "items": plan.get("columns", []),
                    "length": len(plan.get("columns", [])),
                },
            }
        if plan.get("failure"):
            result["failure"] = {"kind": plan["failure"], "message": "模拟失败"}
        return result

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
        self.experiment_calls.append((action, run_id))
        plan = self.plan.get(self._offset_for(run_id), {})
        if action == "shapes":
            shapes = plan.get("shapes", [])
            return {
                "ok": True,
                "count": len(shapes),
                "shapes": [shape.as_dict(include_runs=True) for shape in shapes],
            }
        if action == "overlay":
            return {"ok": True, "path": str(Path("tmp") / "overlay.png"), "bytes": 10}
        return {"ok": False, "error": {"kind": "invalid_request", "message": action}}

    def _offset_for(self, run_id: str) -> float:
        index = int(run_id.rsplit("_", 1)[-1]) - 1
        if 0 <= index < len(self.run_requests):
            return self.run_requests[index].constants.get("DynOffset", 0)
        return 0


def _plan_from_shapes(shapes_by_offset: dict[float, list[ec.Shape]]) -> dict[float, dict[str, Any]]:
    plan: dict[float, dict[str, Any]] = {}
    for offset, shapes in shapes_by_offset.items():
        areas = [shape.area for shape in shapes]
        plan[offset] = {
            "status": "ok",
            "count": len(shapes),
            "areas": areas,
            "rows": [round(shape.row, 3) for shape in shapes],
            "columns": [round(shape.column, 3) for shape in shapes],
            "shapes": shapes,
        }
    return plan


# ---------------------------------------------------------------------------
# 4. sweep_parameters 编排
# ---------------------------------------------------------------------------


def test_sweep_finds_the_golden_matching_candidate(tmp_path: Path) -> None:
    golden_shapes = _coin_field()
    # offset=5 完全正确；offset=3 数量对但含拆分+漏检；offset=7 数量不足
    # 拆 1 枚成左右两半（+1），再漏掉 1 枚（-1）：总数仍是 16
    target = golden_shapes[0]
    middle = (target.bbox[3] - target.bbox[1]) // 2 + target.bbox[1]
    left_runs = [[row, begin, min(end, middle)] for row, begin, end in (target.runs or ())]
    right_runs = [
        [row, max(begin, middle + 1), end]
        for row, begin, end in (target.runs or ())
        if end >= middle + 1
    ]
    broken = [
        ec.shape_from_runs(1, left_runs),
        ec.shape_from_runs(2, right_runs),
    ] + [
        ec.shape_from_runs(index, shape.runs or ())
        for index, shape in enumerate(golden_shapes[2:], start=3)
    ]
    assert len(broken) == 16
    plan = _plan_from_shapes({3.0: broken, 5.0: golden_shapes})
    plan[7.0] = {"status": "ok", "count": 5, "areas": [1500] * 5}
    controller = _FakeController(plan)
    request = sweep_mod.SweepRequest(
        script=Path("coin.hdev"),
        grid={"DynOffset": {"values": [3, 5, 7]}},
        golden=ec.Golden(
            shapes=tuple(golden_shapes),
            verified=True,
            purpose=ec.GOLDEN_PURPOSE_MECHANISM,
        ),
        evidence_dir=tmp_path,
        include_overlay=False,
    )
    result = sweep_mod.run_sweep(controller, request)

    assert result["ok"] is True
    assert result["candidates_total"] == 3
    assert result["candidates_run"] == 2  # stop_on_pass 在 5 处提前结束
    assert result["stopped_early"] is True
    assert result["selection"]["best"]["parameters"] == {"DynOffset": 5}
    assert result["selection"]["best"]["verdict"] == "pass"
    entries = result["entries"]
    assert entries[0]["verdict"] == "geometry_failed"
    assert entries[0]["count"] == 16  # 数量相同
    assert entries[1]["verdict"] == "pass"
    assert result["summary"]["count_same_but_geometry_failed"] == [1]
    # 证据落盘：CSV + JSON 同时存在，且 CSV 含「数量相同但失败」的那一行
    evidence = Path(result["evidence"]["dir"])
    assert (evidence / "sweep.csv").is_file()
    assert (evidence / "sweep.json").is_file()
    rows = list(csv.DictReader(io.StringIO(
        (evidence / "sweep.csv").read_text(encoding="utf-8-sig")
    )))
    assert rows[0]["count"] == "16"
    assert rows[0]["verdict"] == "geometry_failed"
    assert rows[0]["split"] not in ("", "0")
    assert rows[0]["missed"] == "1"


def test_sweep_stops_at_run_budget_and_marks_unrun(tmp_path: Path) -> None:
    shapes = _coin_field()
    plan = _plan_from_shapes({float(off): shapes for off in range(3, 9)})
    controller = _FakeController(plan)
    request = sweep_mod.SweepRequest(
        script=Path("coin.hdev"),
        grid={"DynOffset": {"values": [3, 4, 5, 6, 7, 8]}},
        golden=ec.Golden(shapes=tuple(shapes), verified=False),
        max_runs=2,
        stop_on_pass=False,
        evidence_dir=tmp_path,
        include_overlay=False,
    )
    result = sweep_mod.run_sweep(controller, request)
    assert result["candidates_run"] == 2
    assert len(result["candidates_not_run"]) == 4
    assert {item["status"] for item in result["candidates_not_run"]} == {"not_run"}
    assert "max_runs=2" in result["stop_reason"]
    assert result["selection"]["basis"] == "exploration"  # 未 verified


def test_sweep_keeps_failed_and_timeout_history(tmp_path: Path) -> None:
    plan = {
        3.0: {"status": "timeout"},
        5.0: {"status": "failed", "failure": "program_syntax"},
    }
    controller = _FakeController(plan)
    request = sweep_mod.SweepRequest(
        script=Path("coin.hdev"),
        grid={"DynOffset": {"values": [3, 5]}},
        stop_on_pass=False,
        evidence_dir=tmp_path,
        include_overlay=False,
    )
    result = sweep_mod.run_sweep(controller, request)
    assert result["candidates_run"] == 2
    statuses = [entry["status"] for entry in result["entries"]]
    assert statuses == ["timeout", "failed"]
    assert result["entries"][1]["failure"] == "program_syntax"
    assert all(entry["verdict"] == "not_evaluated" for entry in result["entries"])
    # 证据表里同样保留这两行（历史不丢）
    csv_text = (Path(result["evidence"]["dir"]) / "sweep.csv").read_text(encoding="utf-8-sig")
    assert "timeout" in csv_text and "failed" in csv_text


def test_unverified_golden_still_discloses_count_delta(tmp_path: Path) -> None:
    """未审核 Golden 走 exploration，但「数量差」仍要披露（不能让人以为没比过）。

    独立验收 §7.2-4：Golden 未 verified 时 ``count_only_trap`` 恒为空，导致连
    「5 vs 16」这种明显数量差都不产生任何字段。这里只**披露**，不升级判定。
    """
    short = _coin_field()[:5]
    plan = _plan_from_shapes({5.0: short})
    plan[7.0] = {"status": "ok", "count": 5, "areas": [1500] * 5}
    controller = _FakeController(plan)
    request = sweep_mod.SweepRequest(
        script=Path("coin.hdev"),
        grid={"DynOffset": {"values": [5, 7]}},
        golden=ec.Golden(shapes=tuple(_coin_field()), verified=False),
        stop_on_pass=False,
        evidence_dir=tmp_path,
        include_overlay=False,
    )
    result = sweep_mod.run_sweep(controller, request)
    # 判定仍降级为 exploration（未审核的 Golden 不是验收依据）
    assert result["selection"]["basis"] == "exploration"
    assert all(entry["verdict"] == "not_evaluated" for entry in result["entries"])
    # 但数量差异被显式披露到条目与汇总两处
    assert [entry["count_delta"] for entry in result["entries"]] == [-11, -11]
    assert result["entries"][0]["golden_count"] == 16
    mismatched = result["summary"]["count_mismatched_candidates"]
    assert [item["candidate_index"] for item in mismatched] == [1, 2]
    assert {item["count_delta"] for item in mismatched} == {-11}


def test_compare_runs_discloses_count_mismatch_for_unverified_golden(tmp_path: Path) -> None:
    """compare_runs 在未审核 Golden 下同样披露数量差（不产生 geometry_failed）。"""
    golden = _coin_field()
    runs_dir = tmp_path / "runs"
    _write_run(runs_dir, "run_full", shapes=golden, count=16)
    _write_run(runs_dir, "run_half", shapes=golden[:8], count=8)
    result = sweep_mod.compare_runs(
        _FakeController({}),
        sweep_mod.CompareRequest(
            run_ids=("run_full", "run_half"),
            golden=ec.Golden(shapes=tuple(golden), verified=False),
        ),
        runs_dir=runs_dir,
    )
    assert result["ok"] is True
    assert result["count_only_trap"] == []
    mismatches = {item["label"]: item for item in result["count_mismatches"]}
    assert set(mismatches) == {"run2"}
    assert mismatches["run2"]["count"] == 8
    assert mismatches["run2"]["golden_count"] == 16
    assert mismatches["run2"]["count_delta"] == -8


def test_sweep_without_golden_does_not_claim_best(tmp_path: Path) -> None:
    controller = _FakeController(_plan_from_shapes({5.0: _coin_field()}))
    request = sweep_mod.SweepRequest(
        script=Path("coin.hdev"),
        grid={"DynOffset": {"values": [5]}},
        evidence_dir=tmp_path,
        include_overlay=False,
    )
    result = sweep_mod.run_sweep(controller, request)
    assert result["selection"]["basis"] == "exploration"
    assert "不构成精度验收" in result["selection"]["note"]
    assert result["golden"] is None


def test_sweep_rejects_empty_grid() -> None:
    controller = _FakeController({})
    with pytest.raises(ec.ExperimentError):
        sweep_mod.run_sweep(
            controller,
            sweep_mod.SweepRequest(script=Path("coin.hdev"), grid={}),
        )


# ---------------------------------------------------------------------------
# 5. compare_runs
# ---------------------------------------------------------------------------


def _bound_input(sha: str, path: str = "img.png") -> dict[str, Any]:
    """执行绑定输入（``iconic_input``）。

    受控 fixture：模拟 Worker 回执确认该图被加载进 HCall，且执行前后指纹稳定
    （``sha256_before`` 与 ``sha256`` 相同）。
    """
    return {
        "path": path,
        "exists": True,
        "sha256": sha,
        "sha256_before": sha,
        "source": contract.INPUT_SOURCE_ICONIC,
    }


def _write_run(
    runs_dir: Path,
    run_id: str,
    *,
    shapes: list[ec.Shape],
    count: int | None,
    request: dict[str, Any] | None = None,
) -> None:
    run_dir = runs_dir / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    variables: dict[str, Any] = {
        "Area": {"items": [shape.area for shape in shapes], "length": len(shapes)},
        "Row": {"items": [shape.row for shape in shapes], "length": len(shapes)},
        "Column": {"items": [shape.column for shape in shapes], "length": len(shapes)},
    }
    if count is not None:
        variables["CoinCount"] = {"items": [count], "length": 1}
    (run_dir / "run.json").write_text(
        json.dumps(
            {
                "run_id": run_id,
                "status": "ok",
                "exit_status": 0,
                "script_sha256": "d" * 64,
                "source_unchanged": True,
                "inputs": [_bound_input("e" * 64)],
                **({"request": request} if request is not None else {}),
                "variables": variables,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (run_dir / "shapes.json").write_text(
        json.dumps(
            {"run_id": run_id, "count": len(shapes),
             "shapes": [shape.as_dict(include_runs=True) for shape in shapes]},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def test_compare_runs_flags_same_count_geometry_failure(tmp_path: Path) -> None:
    golden = _coin_field()
    target = golden[0]
    middle = (target.bbox[3] - target.bbox[1]) // 2 + target.bbox[1]
    left_runs = [[row, begin, min(end, middle)] for row, begin, end in (target.runs or ())]
    right_runs = [
        [row, max(begin, middle + 1), end]
        for row, begin, end in (target.runs or ())
        if end >= middle + 1
    ]
    broken = [ec.shape_from_runs(1, left_runs), ec.shape_from_runs(2, right_runs)] + [
        ec.shape_from_runs(index, shape.runs or ())
        for index, shape in enumerate(golden[2:], start=3)
    ]
    assert len(broken) == 16  # 数量与 Golden 相同
    runs_dir = tmp_path / "runs"
    _write_run(runs_dir, "run_good", shapes=golden, count=16)
    _write_run(runs_dir, "run_broken", shapes=broken, count=16)

    result = sweep_mod.compare_runs(
        _FakeController({}),
        sweep_mod.CompareRequest(
            run_ids=("run_good", "run_broken"),
            golden=ec.Golden(
                shapes=tuple(golden),
                verified=True,
                purpose=ec.GOLDEN_PURPOSE_MECHANISM,
            ),
        ),
        runs_dir=runs_dir,
    )
    assert result["ok"] is True
    verdicts = {entry["label"]: entry for entry in result["verdicts"]}
    assert verdicts["run1"]["verdict"] == "pass"
    assert verdicts["run2"]["verdict"] == "geometry_failed"
    # 数量相同陷阱被显式点名
    assert result["count_only_trap"]
    assert result["count_only_trap"][0]["label"] == "run2"
    assert result["count_only_trap"][0]["count"] == 16
    # 两 run 之间的相互比较也必须显示不一致
    comparison = result["comparisons"][0]
    assert comparison["available"] is True
    assert comparison["identical"] is False


def test_compare_runs_accepts_historical_empty_mapping(tmp_path: Path) -> None:
    """历史 run.json 里 ``output_mapping={}`` 等价于「没声明」，照旧可 compare。

    Ticket #5 之前每次单次 run 都落盘 ``{}``（``RunRequest`` 的缺省值）。把它判成
    损坏会让既有历史全部失去可比性，这是必须守住的兼容面。
    """
    golden = _coin_field()
    runs_dir = tmp_path / "runs"
    _write_run(runs_dir, "run_a", shapes=golden, count=16,
               request={"output_mapping": {}})
    _write_run(runs_dir, "run_b", shapes=golden, count=16,
               request={"output_mapping": {}})

    result = sweep_mod.compare_runs(
        _FakeController({}), sweep_mod.CompareRequest(run_ids=("run_a", "run_b")),
        runs_dir=runs_dir,
    )
    assert result["ok"] is True
    assert result["summary"]["missing_runs"] == 0
    assert result["comparisons"][0]["identical"] is True


def test_compare_runs_rejects_historical_nonempty_bad_mapping(tmp_path: Path) -> None:
    """非空但非法的历史映射仍要结构化报错，不能被当成硬币配置蒙混过去。"""
    golden = _coin_field()
    runs_dir = tmp_path / "runs"
    _write_run(runs_dir, "run_good", shapes=golden, count=16)
    _write_run(runs_dir, "run_bad", shapes=golden, count=16,
               request={"output_mapping": {"count": "CoinCount"}})  # 缺其余三个角色

    result = sweep_mod.compare_runs(
        _FakeController({}), sweep_mod.CompareRequest(run_ids=("run_good", "run_bad")),
        runs_dir=runs_dir,
    )
    assert result["ok"] is True
    assert result["summary"]["missing_runs"] == 1
    error = result["unavailable_runs"][0]["error"]
    assert error["kind"] == "output_mapping_invalid"
    assert error["field"] == "output_mapping"


def test_compare_runs_reads_declared_identity_not_mapping_content(tmp_path: Path) -> None:
    """声明身份与映射内容分开判断：落盘了完整映射也可以是「没声明」。

    sweep 省略映射时同样落盘完整映射（compare 要读），若靠「dict 非空」判断，
    会把旧请求误当显式声明，缺 count 时就不推导、直接报 missing。
    """
    golden = _coin_field()
    full_mapping = ec.default_output_mapping().as_dict()
    runs_dir = tmp_path / "runs"
    # 未声明：sweep 落盘了完整映射，但缺 count 仍按数组长度推导。
    _write_run(runs_dir, "run_implicit", shapes=golden, count=None,
               request={"output_mapping": dict(full_mapping),
                        "mapping_declared": False})
    # 显式声明：同一份映射，缺 count 必须报 output_variable_missing。
    _write_run(runs_dir, "run_explicit", shapes=golden, count=None,
               request={"output_mapping": dict(full_mapping),
                        "mapping_declared": True})

    implicit = sweep_mod.compare_runs(
        _FakeController({}),
        sweep_mod.CompareRequest(run_ids=("run_implicit", "run_implicit")),
        runs_dir=runs_dir,
    )
    assert implicit["summary"]["missing_runs"] == 0
    implicit_run = implicit["runs"][0]
    assert implicit_run["count"] == len(golden)
    assert implicit_run["count_derived"] is True
    assert implicit_run["output_diagnostic"] is None

    explicit = sweep_mod.compare_runs(
        _FakeController({}),
        sweep_mod.CompareRequest(run_ids=("run_explicit", "run_explicit")),
        runs_dir=runs_dir,
    )
    explicit_run = explicit["runs"][0]
    assert explicit_run["count"] is None
    assert explicit_run["count_derived"] is False
    diagnostic = explicit_run["output_diagnostic"]
    assert diagnostic["kind"] == "output_variable_missing"
    assert diagnostic["field"] == "output_mapping.count"


def test_compare_runs_reports_unavailable_runs(tmp_path: Path) -> None:
    runs_dir = tmp_path / "runs"
    _write_run(runs_dir, "run_good", shapes=_coin_field(), count=16)
    result = sweep_mod.compare_runs(
        _FakeController({}),
        sweep_mod.CompareRequest(run_ids=("run_good", "run_missing")),
        runs_dir=runs_dir,
    )
    assert result["ok"] is True
    assert result["summary"]["missing_runs"] == 1
    assert result["unavailable_runs"][0]["error"]["kind"] == "run_not_found"


def test_compare_runs_requires_two_ids(tmp_path: Path) -> None:
    with pytest.raises(ec.ExperimentError):
        sweep_mod.compare_runs(
            _FakeController({}),
            sweep_mod.CompareRequest(run_ids=("only_one",)),
            runs_dir=tmp_path,
        )


# ---------------------------------------------------------------------------
# 6. Golden 读写
# ---------------------------------------------------------------------------


def test_golden_roundtrip_and_schema_guard(tmp_path: Path) -> None:
    golden = ec.Golden(
        shapes=tuple(_coin_field()),
        source_image_sha256="f" * 64,
        method=ec.GOLDEN_METHOD,
        note="test",
        verified=True,
        verified_by="unit-test",
    )
    saved = ec.save_golden(golden, tmp_path / "golden.json")
    assert saved["sha256"]
    restored = ec.load_golden(tmp_path / "golden.json")
    assert len(restored.shapes) == 16
    assert restored.verified is True
    assert restored.verified_by == "unit-test"
    assert restored.source_image_sha256 == "f" * 64

    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"schema_version": 99, "shapes": []}), encoding="utf-8")
    with pytest.raises(ec.ExperimentError):
        ec.load_golden(bad)
    corrupt = tmp_path / "corrupt.json"
    corrupt.write_text("{not json", encoding="utf-8")
    with pytest.raises(ec.ExperimentError):
        ec.load_golden(corrupt)


def test_golden_rejects_empty_shapes() -> None:
    with pytest.raises(ec.ExperimentError):
        ec.golden_from_dict({"shapes": []})


# ---------------------------------------------------------------------------
# 7. CSV 形状
# ---------------------------------------------------------------------------


def test_csv_has_fixed_columns_and_escapes() -> None:
    entries = [
        {
            "candidate_index": 1,
            "run_id": "run_x",
            "status": "ok",
            "parameters": {"DynOffset": 5, "note": 'a,b"c'},
            "count": 16,
            "geometry": {"counts": {"matched": 16}, "min_iou": 0.95},
        }
    ]
    text = ec.entries_to_csv(entries)
    header = text.splitlines()[0].split(",")
    assert header == list(ec.CSV_COLUMNS)
    rows = list(csv.DictReader(io.StringIO(text)))
    assert rows[0]["run_id"] == "run_x"
    assert rows[0]["matched"] == "16"
    assert '"' in text  # 逗号/引号被转义


def test_rank_key_prefers_pass_over_count() -> None:
    passing = {"status": "ok", "candidate_index": 2,
               "geometry": {"counts": {"matched": 16}, "error_count": 0, "min_iou": 0.9}}
    failing = {"status": "ok", "candidate_index": 1,
               "geometry": {"counts": {"matched": 15}, "error_count": 1, "min_iou": 0.99}}
    assert ec.select_best([passing, failing])["candidate_index"] == 2


def test_rank_key_is_stable_for_identical_entries() -> None:
    entry = {"status": "ok", "candidate_index": 3, "geometry": {}}
    assert ec.rank_key(entry) == ec.rank_key(dict(entry))


def test_run_metrics_dict_omits_missing_values() -> None:
    metrics = ec.RunMetrics(status="failed")
    payload = metrics.as_dict()
    assert payload["count"] is None
    assert payload["area_mean"] is None
    assert payload["centers"] == []


# ---------------------------------------------------------------------------
# 8. Golden 审核状态与证据（Ticket #2 / R2 / ADR-0005 / T05）
# ---------------------------------------------------------------------------


def _golden_raw(**overrides: Any) -> dict[str, Any]:
    """构造一份合法的 Golden 原始字典（默认是不带审核证据的候选）。"""
    raw: dict[str, Any] = {
        "schema_version": ec.GOLDEN_SCHEMA_VERSION,
        "shapes": [shape.as_dict(include_runs=True) for shape in _coin_field()],
    }
    raw.update(overrides)
    return raw


def test_verified_accepts_only_strict_booleans() -> None:
    """verified 只接受 JSON 布尔；字符串 ``"false"`` 不得再被 bool() 转成真。"""
    for raw in (True, False):
        assert ec.golden_from_dict(_golden_raw(verified=raw)).verified is raw
    # 缺字段 = 候选真值（保持旧文件的兼容读取路径）
    assert ec.golden_from_dict(_golden_raw()).verified is False
    # 其余类型逐项结构化拒绝：字符串、null、数值、容器
    for bad in ("false", "true", None, 0, 1, 0.0, [], {"value": True}):
        with pytest.raises(ec.ExperimentError) as excinfo:
            ec.golden_from_dict(_golden_raw(verified=bad))
        error = excinfo.value
        assert error.kind == "golden_invalid", bad
        assert error.field == "verified", bad
        assert error.expected == "boolean", bad


# ``_coin_field()`` 的手工复算指纹（由测试外部的独立脚本按规范 JSON 口径算出），
# 用作期望值而不是调用被测函数现算，避免「用实现验证实现」。
COIN_FIELD_FINGERPRINT = "2da369091fb3d22e696fc296e59b798b84d523e7255e01de1097922db94cbd6d"


def _review_block(**overrides: Any) -> dict[str, Any]:
    """一份完整、自洽的正式审核证据块（标注指纹与 shapes 实际一致）。"""
    block: dict[str, Any] = {
        "reviewer": "林爷",
        "reviewed_at": "2026-10-24T19:30:00-07:00",
        "method": "逐枚对照原图核对中心/区域/轮廓",
        "annotation_sha256": COIN_FIELD_FINGERPRINT,
        "record": "tmp/local-loop/ticket-02/review.json",
    }
    block.update(overrides)
    return block


def test_golden_review_block_roundtrips_with_fingerprint() -> None:
    """正式审核证据必须能落盘再读回，且标注指纹与实际 shapes 绑定。"""
    raw = _golden_raw(verified=True, purpose="formal_review", review=_review_block())
    golden = ec.golden_from_dict(raw)
    assert golden.purpose == ec.GOLDEN_PURPOSE_FORMAL
    assert golden.review is not None
    assert golden.review.reviewed_at == "2026-10-24T19:30:00-07:00"
    stored = golden.as_dict()
    restored = ec.golden_from_dict(stored)
    assert restored.review == golden.review
    assert restored.purpose == golden.purpose


def test_golden_rejects_review_fingerprint_mismatch() -> None:
    """审核标注指纹与实际标注不一致 → 加载即报错（不能悄悄降级）。"""
    raw = _golden_raw(
        verified=True, purpose="formal_review", review=_review_block(annotation_sha256="0" * 64)
    )
    with pytest.raises(ec.ExperimentError) as excinfo:
        ec.golden_from_dict(raw)
    error = excinfo.value
    assert error.kind == "golden_review_mismatch"
    assert error.field == "review.annotation_sha256"
    assert error.expected == COIN_FIELD_FINGERPRINT


def test_golden_rejects_review_time_without_timezone() -> None:
    """审核时间必须带时区，否则「什么时候审的」无法复现。"""
    raw = _golden_raw(
        verified=True, purpose="formal_review", review=_review_block(reviewed_at="2026-10-24T19:30:00")
    )
    with pytest.raises(ec.ExperimentError) as excinfo:
        ec.golden_from_dict(raw)
    assert excinfo.value.kind == "golden_invalid"
    assert excinfo.value.field == "review.reviewed_at"


def test_golden_rejects_unknown_purpose() -> None:
    with pytest.raises(ec.ExperimentError) as excinfo:
        ec.golden_from_dict(_golden_raw(purpose="looks-good"))
    assert excinfo.value.kind == "golden_invalid"
    assert excinfo.value.field == "purpose"


def _golden(shapes: Any = None, **kwargs: Any) -> ec.Golden:
    """按用途构造 Golden；机制测试用途显式声明，避免误当精度结论。"""
    return ec.Golden(shapes=tuple(shapes if shapes is not None else _coin_field()), **kwargs)


def test_bare_verified_true_without_review_is_unverified() -> None:
    """Ticket #2：只有布尔 true、没有审核证据时不得产出精度结论。"""
    golden = _golden(verified=True, verified_by="someone")
    metrics = ec.RunMetrics(status="ok", count=16, shapes=tuple(_coin_field()))
    verdict = ec.evaluate_against_golden(metrics, golden)
    assert verdict.verdict == ec.VERDICT_NOT_EVALUATED
    assert verdict.acceptance == ec.ACCEPTANCE_UNVERIFIED
    assert verdict.selection_basis == ec.SELECTION_UNVERIFIED
    assert "审核证据" in verdict.reason
    payload = verdict.as_dict()
    assert payload["acceptance"] == ec.ACCEPTANCE_UNVERIFIED
    assert payload["missing_review_fields"], "必须逐项披露缺了哪些证据字段"


def test_formal_review_with_evidence_yields_precision() -> None:
    shapes = _coin_field()
    golden = _golden(
        shapes,
        verified=True,
        purpose=ec.GOLDEN_PURPOSE_FORMAL,
        source_image_sha256="c" * 64,
        review=ec.GoldenReview(
            reviewer="林爷",
            reviewed_at="2026-10-24T19:30:00-07:00",
            method="逐枚对照原图",
            annotation_sha256=ec.annotation_fingerprint(tuple(shapes)),
            record="tmp/local-loop/ticket-02/review.json",
        ),
    )
    metrics = ec.RunMetrics(
        status="ok",
        count=16,
        shapes=tuple(shapes),
        image_sha256="c" * 64,
        input_images=(_bound_input("c" * 64),),
    )
    verdict = ec.evaluate_against_golden(metrics, golden)
    assert verdict.verdict == ec.VERDICT_PASS
    assert verdict.acceptance == ec.ACCEPTANCE_PRECISION
    assert verdict.selection_basis == ec.SELECTION_GOLDEN
    assert verdict.missing_review_fields == ()
    assert verdict.image_identity == ec.IDENTITY_MATCHED


def test_mechanism_test_golden_reports_mechanism_acceptance() -> None:
    """机制测试 Golden 可以验证判定逻辑，但结论只能是 mechanism_test。"""
    shapes = _coin_field()
    golden = _golden(shapes, verified=True, purpose=ec.GOLDEN_PURPOSE_MECHANISM)
    metrics = ec.RunMetrics(status="ok", count=16, shapes=tuple(shapes))
    verdict = ec.evaluate_against_golden(metrics, golden)
    assert verdict.verdict == ec.VERDICT_PASS
    assert verdict.acceptance == ec.ACCEPTANCE_MECHANISM
    assert verdict.selection_basis == ec.SELECTION_GOLDEN
    assert "机制" in verdict.reason


def _formal_golden(shapes: Any = None, source_sha: str = "c" * 64) -> ec.Golden:
    shapes = list(shapes if shapes is not None else _coin_field())
    return ec.Golden(
        shapes=tuple(shapes),
        source_image_sha256=source_sha,
        verified=True,
        purpose=ec.GOLDEN_PURPOSE_FORMAL,
        review=ec.GoldenReview(
            reviewer="林爷",
            reviewed_at="2026-10-24T19:30:00-07:00",
            method="逐枚对照原图",
            annotation_sha256=ec.annotation_fingerprint(tuple(shapes)),
            record="tmp/local-loop/ticket-02/review.json",
        ),
    )


def test_sweep_discloses_golden_purpose_and_review(tmp_path: Path) -> None:
    """公开 sweep 回执必须带用途与审核证据，落盘证据同样可复查。"""
    shapes = _coin_field()
    controller = _FakeController(_plan_from_shapes({5.0: shapes}))
    request = sweep_mod.SweepRequest(
        script=Path("coin.hdev"),
        grid={"DynOffset": {"values": [5]}},
        golden=_formal_golden(shapes),
        evidence_dir=tmp_path,
        include_overlay=False,
    )
    result = sweep_mod.run_sweep(controller, request)
    golden_block = result["golden"]
    assert golden_block["purpose"] == ec.GOLDEN_PURPOSE_FORMAL
    assert golden_block["review"]["reviewer"] == "林爷"
    assert golden_block["missing_review_fields"] == []
    entry = result["entries"][0]
    assert entry["acceptance"] == ec.ACCEPTANCE_PRECISION
    assert result["selection"]["acceptance"] == ec.ACCEPTANCE_PRECISION
    stored = json.loads((Path(result["evidence"]["dir"]) / "sweep.json").read_text("utf-8"))
    assert stored["golden"]["purpose"] == ec.GOLDEN_PURPOSE_FORMAL
    assert stored["entries"][0]["acceptance"] == ec.ACCEPTANCE_PRECISION


def test_sweep_bare_verified_true_is_unverified_but_keeps_geometry(tmp_path: Path) -> None:
    """旧文件（bare verified=true 缺证据）读入后按票据给 UNVERIFIED，不拒绝。"""
    shapes = _coin_field()
    legacy = ec.golden_from_dict(
        {
            "schema_version": 1,
            "verified": True,
            "shapes": [shape.as_dict(include_runs=True) for shape in shapes],
        }
    )
    controller = _FakeController(_plan_from_shapes({5.0: shapes}))
    result = sweep_mod.run_sweep(
        controller,
        sweep_mod.SweepRequest(
            script=Path("coin.hdev"),
            grid={"DynOffset": {"values": [5]}},
            golden=legacy,
            evidence_dir=tmp_path,
            include_overlay=False,
        ),
    )
    entry = result["entries"][0]
    assert entry["verdict"] == ec.VERDICT_NOT_EVALUATED
    assert entry["acceptance"] == ec.ACCEPTANCE_UNVERIFIED
    assert entry["missing_review_fields"]
    # 空间比较结果仍然保留，便于人工核对
    assert entry["geometry"] is not None
    assert result["selection"]["basis"] == ec.SELECTION_UNVERIFIED


def test_compare_runs_discloses_acceptance_and_review(tmp_path: Path) -> None:
    shapes = _coin_field()
    runs_dir = tmp_path / "runs"
    _write_run(runs_dir, "run_a", shapes=shapes, count=16)
    _write_run(runs_dir, "run_b", shapes=shapes, count=16)
    result = sweep_mod.compare_runs(
        _FakeController({}),
        sweep_mod.CompareRequest(
            run_ids=("run_a", "run_b"), golden=_formal_golden(shapes, source_sha="e" * 64)
        ),
        runs_dir=runs_dir,
    )
    assert result["golden"]["purpose"] == ec.GOLDEN_PURPOSE_FORMAL
    assert result["golden"]["review"]["reviewer"] == "林爷"
    assert result["verdicts"][0]["acceptance"] == ec.ACCEPTANCE_PRECISION
    assert result["summary"]["acceptance"] == ec.ACCEPTANCE_PRECISION


def test_golden_with_candidate_purpose_never_yields_precision() -> None:
    """purpose=candidate 即使带齐审核证据，也只能探索——用途由调用方显式声明。"""
    shapes = _coin_field()
    golden = _golden(
        shapes,
        verified=True,
        purpose=ec.GOLDEN_PURPOSE_CANDIDATE,
        review=ec.GoldenReview(
            reviewer="林爷",
            reviewed_at="2026-10-24T19:30:00-07:00",
            method="逐枚对照原图",
            annotation_sha256=ec.annotation_fingerprint(tuple(shapes)),
            record="tmp/local-loop/ticket-02/review.json",
        ),
    )
    metrics = ec.RunMetrics(status="ok", count=16, shapes=tuple(shapes))
    verdict = ec.evaluate_against_golden(metrics, golden)
    assert verdict.verdict == ec.VERDICT_NOT_EVALUATED
    assert verdict.acceptance == ec.ACCEPTANCE_EXPLORATION
    assert "candidate" in verdict.reason


def test_formal_review_without_record_is_unverified() -> None:
    """formal_review 必须有可追溯的审核记录，只写人/时间/方法/指纹不够。"""
    shapes = _coin_field()
    golden = _golden(
        shapes,
        verified=True,
        purpose=ec.GOLDEN_PURPOSE_FORMAL,
        review=ec.GoldenReview(
            reviewer="林爷",
            reviewed_at="2026-10-24T19:30:00-07:00",
            method="逐枚对照原图",
            annotation_sha256=ec.annotation_fingerprint(tuple(shapes)),
        ),
    )
    metrics = ec.RunMetrics(status="ok", count=16, shapes=tuple(shapes))
    verdict = ec.evaluate_against_golden(metrics, golden)
    assert verdict.verdict == ec.VERDICT_NOT_EVALUATED
    assert verdict.acceptance == ec.ACCEPTANCE_UNVERIFIED
    assert verdict.missing_review_fields == ("record",)


def test_mechanism_test_does_not_require_formal_record() -> None:
    """机制测试用途不要求 formal 的 record，但仍不得冒充精度。"""
    shapes = _coin_field()
    golden = _golden(shapes, verified=True, purpose=ec.GOLDEN_PURPOSE_MECHANISM)
    metrics = ec.RunMetrics(status="ok", count=16, shapes=tuple(shapes))
    verdict = ec.evaluate_against_golden(metrics, golden)
    assert verdict.verdict == ec.VERDICT_PASS
    assert verdict.acceptance == ec.ACCEPTANCE_MECHANISM


def test_precision_requires_same_source_image() -> None:
    """ADR-0005 决策 1：正式精度必须核对运行原图与 Golden 来源原图是同一张。"""
    shapes = _coin_field()
    golden = _formal_golden(shapes)
    object.__setattr__(golden, "source_image_sha256", "a" * 64)
    metrics = ec.RunMetrics(
        status="ok",
        count=16,
        shapes=tuple(shapes),
        image_sha256="a" * 64,
        input_images=(_bound_input("a" * 64),),
    )
    matched = ec.evaluate_against_golden(metrics, golden)
    assert matched.acceptance == ec.ACCEPTANCE_PRECISION
    assert matched.image_identity == ec.IDENTITY_MATCHED


def test_summary_only_image_sha_cannot_claim_precision() -> None:
    """Ticket #3 / P1：仅 ``image_sha256`` 汇总没有执行绑定证据，不得判 precision。"""
    shapes = _coin_field()
    golden = _formal_golden(shapes)
    object.__setattr__(golden, "source_image_sha256", "a" * 64)
    metrics = ec.RunMetrics(
        status="ok", count=16, shapes=tuple(shapes), image_sha256="a" * 64
    )
    verdict = ec.evaluate_against_golden(metrics, golden)
    assert verdict.image_identity == ec.IDENTITY_UNVERIFIED
    assert verdict.acceptance == ec.ACCEPTANCE_UNVERIFIED
    assert verdict.identity is not None
    assert verdict.identity.reason_kind == ec.IDENTITY_REASON_INPUT_NOT_BOUND


def test_missing_image_identity_degrades_precision_to_unverified() -> None:
    """只有布尔 true 与审查证据、但缺图像身份时不得给 precision。"""
    shapes = _coin_field()
    golden = _formal_golden(shapes, source_sha="")  # Golden 未记录来源原图
    metrics = ec.RunMetrics(status="ok", count=16, shapes=tuple(shapes))
    verdict = ec.evaluate_against_golden(metrics, golden)
    assert verdict.acceptance == ec.ACCEPTANCE_UNVERIFIED
    assert verdict.image_identity == ec.IDENTITY_UNVERIFIED
    assert "图像身份" in verdict.reason


def test_conflicting_image_identity_degrades_precision() -> None:
    """同几何配不同来源原图：结论必须降级，不能因为几何巧合判精度。"""
    shapes = _coin_field()
    golden = _formal_golden(shapes)
    object.__setattr__(golden, "source_image_sha256", "a" * 64)
    metrics = ec.RunMetrics(
        status="ok",
        count=16,
        shapes=tuple(shapes),
        image_sha256="b" * 64,
        input_images=(_bound_input("b" * 64),),
    )
    verdict = ec.evaluate_against_golden(metrics, golden)
    assert verdict.acceptance == ec.ACCEPTANCE_UNVERIFIED
    assert verdict.image_identity == ec.IDENTITY_CONFLICT
    assert verdict.verdict == ec.VERDICT_NOT_EVALUATED


def test_sweep_with_candidate_purpose_stays_exploration(tmp_path: Path) -> None:
    """sweep 的整体结论必须与逐条判定一致：candidate 带齐证据也只是探索。"""
    shapes = _coin_field()
    controller = _FakeController(_plan_from_shapes({5.0: shapes}))
    candidate = _golden(
        shapes,
        verified=True,
        purpose=ec.GOLDEN_PURPOSE_CANDIDATE,
        source_image_sha256="c" * 64,
        review=ec.GoldenReview(
            reviewer="林爷",
            reviewed_at="2026-10-24T19:30:00-07:00",
            method="逐枚对照原图",
            annotation_sha256=ec.annotation_fingerprint(tuple(shapes)),
            record="tmp/local-loop/ticket-02/review.json",
        ),
    )
    result = sweep_mod.run_sweep(
        controller,
        sweep_mod.SweepRequest(
            script=Path("coin.hdev"),
            grid={"DynOffset": {"values": [5]}},
            golden=candidate,
            evidence_dir=tmp_path,
            include_overlay=False,
        ),
    )
    assert result["entries"][0]["acceptance"] == ec.ACCEPTANCE_EXPLORATION
    assert result["selection"]["acceptance"] == ec.ACCEPTANCE_EXPLORATION
    assert result["selection"]["basis"] == ec.SELECTION_EXPLORATION


def test_sweep_degrades_overall_acceptance_when_image_identity_missing(
    tmp_path: Path,
) -> None:
    """Golden 证据齐全但缺来源原图时，整批结论不得高于 unverified。"""
    shapes = _coin_field()
    controller = _FakeController(_plan_from_shapes({5.0: shapes}))
    result = sweep_mod.run_sweep(
        controller,
        sweep_mod.SweepRequest(
            script=Path("coin.hdev"),
            grid={"DynOffset": {"values": [5]}},
            golden=_formal_golden(shapes, source_sha=""),
            evidence_dir=tmp_path,
            include_overlay=False,
        ),
    )
    assert result["entries"][0]["image_identity"] == ec.IDENTITY_UNVERIFIED
    assert result["entries"][0]["acceptance"] == ec.ACCEPTANCE_UNVERIFIED
    assert result["selection"]["acceptance"] == ec.ACCEPTANCE_UNVERIFIED
    assert result["selection"]["basis"] == ec.SELECTION_UNVERIFIED


def test_annotation_fingerprint_matches_hand_written_canonical_form() -> None:
    """指纹口径要能被第三方复算：测试里手写规范 JSON，不调用被测函数。"""
    import hashlib

    shapes = sorted(_coin_field(), key=lambda item: item.index)
    canonical = [
        {
            "index": shape.index,
            "area": shape.area,
            "row": round(shape.row, 6),
            "column": round(shape.column, 6),
            "bbox": list(shape.bbox),
            "runs": [list(run) for run in shape.runs] if shape.runs is not None else None,
            "reduced": shape.reduced,
        }
        for shape in shapes
    ]
    text = json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    expected = hashlib.sha256(text.encode("utf-8")).hexdigest()
    assert ec.annotation_fingerprint(tuple(shapes)) == expected
    # 任何一枚几何变化都必须改变指纹（否则审核记录绑不住实际标注）
    moved = list(shapes)
    moved[0] = dataclasses.replace(moved[0], row=moved[0].row + 1.0)
    assert ec.annotation_fingerprint(tuple(moved)) != expected


def test_golden_rejects_unsupported_schema_version_with_actual() -> None:
    """不支持的 schema 版本要说明「能接受什么」并给出实际值，而不是只报当前版本。"""
    with pytest.raises(ec.ExperimentError) as excinfo:
        ec.golden_from_dict(_golden_raw(schema_version=3))
    error = excinfo.value
    assert error.kind == "golden_invalid"
    assert error.field == "schema_version"
    assert error.expected == "/".join(str(item) for item in ec.GOLDEN_SCHEMA_VERSIONS)
    assert error.actual == 3
    assert "1/2" in str(error)


def test_mechanism_golden_reports_no_missing_review_fields() -> None:
    """机制测试用途不要求人工审核：证据块不该同时给 mechanism_test 与四项缺证据。"""
    shapes = _coin_field()
    golden = _golden(shapes, verified=True, purpose=ec.GOLDEN_PURPOSE_MECHANISM)
    assert golden.missing_review_fields == ()
    block = golden.evidence_block()
    assert block["missing_review_fields"] == []
    metrics = ec.RunMetrics(status="ok", count=16, shapes=tuple(shapes))
    verdict = ec.evaluate_against_golden(metrics, golden)
    assert verdict.acceptance == ec.ACCEPTANCE_MECHANISM
    assert verdict.missing_review_fields == ()


def test_golden_read_rejects_conflicting_verified_by() -> None:
    """读取路径也要核对 verified_by 与 review.reviewer：手工改过的文件同样算数。"""
    raw = _golden_raw(
        verified=True,
        verified_by="别人",
        purpose="formal_review",
        review=_review_block(),
    )
    with pytest.raises(ec.ExperimentError) as excinfo:
        ec.golden_from_dict(raw)
    error = excinfo.value
    assert error.kind == "golden_invalid"
    assert error.field == "verified_by"
    assert error.expected == "林爷"
    assert error.actual == "别人"


@pytest.mark.parametrize("bad", ["2", 2.0, None, True, [], {"v": 2}])
def test_golden_rejects_non_integer_schema_version(bad: Any) -> None:
    """schema_version 不能被 int() 猜：字符串/浮点/null/true/容器都结构化拒绝。"""
    with pytest.raises(ec.ExperimentError) as excinfo:
        ec.golden_from_dict(_golden_raw(schema_version=bad))
    error = excinfo.value
    assert error.kind == "golden_invalid"
    assert error.field == "schema_version"
    assert error.expected in ("integer", "/".join(str(item) for item in ec.GOLDEN_SCHEMA_VERSIONS))
    assert error.actual == bad


def test_verdicts_without_golden_geometry_mark_identity_not_applicable() -> None:
    """未做身份核验的判定不能报 unverified，否则会被读成「核验失败」。"""
    shapes = _coin_field()
    metrics = ec.RunMetrics(status="ok", count=16, shapes=tuple(shapes))
    no_golden = ec.evaluate_against_golden(metrics, None)
    assert no_golden.image_identity == ec.IDENTITY_NOT_APPLICABLE
    no_count = ec.evaluate_against_golden(ec.RunMetrics(status="failed", count=None), None)
    assert no_count.image_identity == ec.IDENTITY_NOT_APPLICABLE
    unverified = ec.evaluate_against_golden(
        metrics, _golden(shapes, verified=False), 
    )
    assert unverified.image_identity == ec.IDENTITY_NOT_APPLICABLE


def test_sweep_with_all_runs_failed_does_not_claim_precision(tmp_path: Path) -> None:
    """正式审核 Golden + 全部候选超时：整批不得声称 precision，也不得报 golden 依据。"""
    controller = _FakeController({5.0: {"status": "timeout"}, 6.0: {"status": "failed"}})
    result = sweep_mod.run_sweep(
        controller,
        sweep_mod.SweepRequest(
            script=Path("coin.hdev"),
            grid={"DynOffset": {"values": [5, 6]}},
            golden=_formal_golden(),
            evidence_dir=tmp_path,
            include_overlay=False,
        ),
    )
    assert {entry["acceptance"] for entry in result["entries"]} == {
        ec.ACCEPTANCE_EXPLORATION
    }
    assert result["selection"]["acceptance"] == ec.ACCEPTANCE_EXPLORATION
    assert result["selection"]["basis"] == ec.SELECTION_EXPLORATION
    assert "不构成精度验收" in result["selection"]["note"]


def test_sweep_records_golden_source_path_and_sha(tmp_path: Path) -> None:
    """父规格：保存实际使用的 Golden —— 回执与落盘都要能定位到那份文件。"""
    import hashlib

    shapes = _coin_field()
    golden_path = tmp_path / "golden.json"
    payload = _formal_golden(shapes).as_dict(include_runs=True)
    golden_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    expected_sha = hashlib.sha256(golden_path.read_bytes()).hexdigest()
    result = sweep_mod.run_sweep(
        _FakeController(_plan_from_shapes({5.0: shapes})),
        sweep_mod.SweepRequest(
            script=Path("coin.hdev"),
            grid={"DynOffset": {"values": [5]}},
            golden_path=golden_path,
            evidence_dir=tmp_path / "sweep",
            include_overlay=False,
        ),
    )
    source = result["golden_source"]
    assert source == {"path": str(golden_path.resolve()), "sha256": expected_sha}
    stored = json.loads((Path(result["evidence"]["dir"]) / "sweep.json").read_text("utf-8"))
    assert stored["golden_source"]["sha256"] == expected_sha


def test_inline_golden_reports_null_source(tmp_path: Path) -> None:
    """内联 Golden 没有文件来源，必须如实给 null，不能编一个路径。"""
    shapes = _coin_field()
    result = sweep_mod.run_sweep(
        _FakeController(_plan_from_shapes({5.0: shapes})),
        sweep_mod.SweepRequest(
            script=Path("coin.hdev"),
            grid={"DynOffset": {"values": [5]}},
            golden=_formal_golden(shapes),
            evidence_dir=tmp_path,
            include_overlay=False,
        ),
    )
    assert result["golden_source"] is None


def test_failed_run_reports_golden_purpose_not_default_candidate() -> None:
    """运行失败时回执仍要给出 Golden 的真实用途，不能回落默认 candidate。"""
    golden = _formal_golden()
    verdict = ec.evaluate_against_golden(ec.RunMetrics(status="timeout", count=None), golden)
    assert verdict.verdict == ec.VERDICT_NOT_EVALUATED
    assert verdict.golden_purpose == ec.GOLDEN_PURPOSE_FORMAL
    assert verdict.image_identity == ec.IDENTITY_NOT_APPLICABLE


def test_multiple_input_images_leave_identity_unverified() -> None:
    """多图运行无法判定哪张对应 Golden：身份必须 unverified，不拿第一张冒充。"""
    shapes = _coin_field()
    metrics = ec.RunMetrics(
        status="ok", count=16, shapes=tuple(shapes), image_sha256=""
    )
    verdict = ec.evaluate_against_golden(metrics, _formal_golden(shapes))
    assert verdict.image_identity == ec.IDENTITY_UNVERIFIED
    assert verdict.acceptance == ec.ACCEPTANCE_UNVERIFIED


def test_sweep_ignores_ambiguous_multi_image_hash(tmp_path: Path) -> None:
    """两次输入哈希时 ``_single_input_sha`` 返回空串，条目身份随之降级。"""
    shapes = _coin_field()

    class _TwoInputController(_FakeController):
        def run(self, request: Any, *, cancel_event: Any = None) -> dict[str, Any]:
            result = super().run(request, cancel_event=cancel_event)
            result["inputs"] = [
                {"path": "a.png", "exists": True, "sha256": "a" * 64},
                {"path": "b.png", "exists": True, "sha256": "b" * 64},
            ]
            return result

    controller = _TwoInputController(_plan_from_shapes({5.0: shapes}))
    result = sweep_mod.run_sweep(
        controller,
        sweep_mod.SweepRequest(
            script=Path("coin.hdev"),
            grid={"DynOffset": {"values": [5]}},
            golden=_formal_golden(shapes),
            evidence_dir=tmp_path,
            include_overlay=False,
        ),
    )
    entry = result["entries"][0]
    assert entry["image_sha256"] == ""
    assert entry["image_identity"] == ec.IDENTITY_UNVERIFIED
    assert entry["acceptance"] == ec.ACCEPTANCE_UNVERIFIED


def test_sweep_mixed_identity_degrades_whole_batch(tmp_path: Path) -> None:
    """同批里只要有一个候选身份不明，整批结论不得高于 unverified。"""
    shapes = _coin_field()

    class _MixedController(_FakeController):
        def run(self, request: Any, *, cancel_event: Any = None) -> dict[str, Any]:
            result = super().run(request, cancel_event=cancel_event)
            # 第二个候选缺输入哈希（例如脚本未声明 input_paths）
            if request.constants.get("DynOffset") == 6:
                result["inputs"] = []
            return result

    controller = _MixedController(_plan_from_shapes({5.0: shapes, 6.0: shapes}))
    result = sweep_mod.run_sweep(
        controller,
        sweep_mod.SweepRequest(
            script=Path("coin.hdev"),
            grid={"DynOffset": {"values": [5, 6]}},
            golden=_formal_golden(shapes),
            stop_on_pass=False,
            evidence_dir=tmp_path,
            include_overlay=False,
        ),
    )
    assert [entry["acceptance"] for entry in result["entries"]] == [
        ec.ACCEPTANCE_PRECISION,
        ec.ACCEPTANCE_UNVERIFIED,
    ]
    assert result["selection"]["acceptance"] == ec.ACCEPTANCE_UNVERIFIED
    assert result["selection"]["basis"] == ec.SELECTION_UNVERIFIED
