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
import io
import json
from pathlib import Path
from typing import Any

import pytest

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
    golden = ec.Golden(shapes=tuple(_coin_field()), verified=True, verified_by="test")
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

    golden_obj = ec.Golden(shapes=tuple(golden), verified=True, verified_by="test")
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
            "inputs": [{"path": "img.png", "exists": True, "sha256": "c" * 64}],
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
        golden=ec.Golden(shapes=tuple(golden_shapes), verified=True),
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


def _write_run(runs_dir: Path, run_id: str, *, shapes: list[ec.Shape], count: int) -> None:
    run_dir = runs_dir / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "run.json").write_text(
        json.dumps(
            {
                "run_id": run_id,
                "status": "ok",
                "exit_status": 0,
                "script_sha256": "d" * 64,
                "source_unchanged": True,
                "inputs": [{"path": "img.png", "exists": True, "sha256": "e" * 64}],
                "variables": {
                    "CoinCount": {"items": [count], "length": 1},
                    "Area": {"items": [shape.area for shape in shapes],
                             "length": len(shapes)},
                    "Row": {"items": [shape.row for shape in shapes], "length": len(shapes)},
                    "Column": {"items": [shape.column for shape in shapes],
                               "length": len(shapes)},
                },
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
            golden=ec.Golden(shapes=tuple(golden), verified=True),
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
