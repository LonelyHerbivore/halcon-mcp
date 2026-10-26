"""Ticket #7：显式评价目标与候选排序的公开边界回归（首切片）。

先只覆盖两个公开行为：

1. 调用方声明目标后，回执按**目标顺序字典序**选出最优候选，并给出可复查的
   排序依据与稳定序号；
2. 未声明目标（旧请求）时，既有 ``selection.best`` 与排序口径保持原值原序；
   新增的 ``objectives`` / ``precision`` / ``legacy`` 等键只是追加披露，不改变
   既有键的取值与相对次序。

真实 HALCON 的测量来源与确定性核验在重负载槽单独运行，这里只用受控
``_FakeController`` 的纯逻辑路径。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from halcon_mcp.runtime import experiment_contract as ec
from halcon_mcp.runtime import sweep as sweep_mod
from halcon_mcp.runtime.objectives import parse_objectives


class _PlanController:
    """按 ``DynOffset`` 回放预置测量结果的受控控制器（不启动 HALCON）。"""

    def __init__(self, plan: dict[float, dict[str, Any]]) -> None:
        self.plan = plan
        self.run_requests: list[Any] = []

    def run(self, request: Any, *, cancel_event: Any = None) -> dict[str, Any]:
        self.run_requests.append(request)
        offset = float(request.constants.get("DynOffset", 0))
        plan = self.plan.get(offset, {})
        result: dict[str, Any] = {
            "ok": plan.get("status", "ok") == "ok",
            "run_id": f"run_{len(self.run_requests)}",
            "status": plan.get("status", "ok"),
            "exit_status": plan.get("exit_status", 0),
            "run_dir": None,
            "inputs": [],
            "source_unchanged": True,
            "object_refs": {"iconic": ["SelectedRegions", "Image"]},
            "variables": {},
        }
        if plan.get("status", "ok") == "ok":
            areas = list(plan.get("areas", []))
            result["variables"] = {
                "CoinCount": {"items": [plan.get("count", len(areas))], "length": 1},
                "Area": {"items": areas, "length": len(areas)},
                "Row": {"items": [float(i) for i in range(len(areas))], "length": len(areas)},
                "Column": {
                    "items": [float(i) for i in range(len(areas))],
                    "length": len(areas),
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
        if action == "shapes":
            return {"ok": True, "count": 0, "shapes": []}
        return {"ok": False, "error": {"kind": "invalid_request", "message": action}}


def _sweep(tmp_path: Path, objectives: list[dict[str, Any]] | None) -> dict[str, Any]:
    # offset=3: 面积均值 2000（最该被最小化排除）；offset=5: 平均 1000；offset=7: 2200
    plan = {
        3.0: {"areas": [2000, 2000, 2000]},
        5.0: {"areas": [1200, 800]},
        7.0: {"areas": [2200]},
    }
    request = sweep_mod.SweepRequest(
        script=Path("coin.hdev"),
        grid={"DynOffset": {"values": [3, 5, 7]}},
        stop_on_pass=False,
        evidence_dir=tmp_path,
        include_overlay=False,
    )
    request.objectives = parse_objectives(objectives)
    return sweep_mod.run_sweep(_PlanController(plan), request)


def test_declared_objectives_rank_candidates_in_declared_order(tmp_path: Path) -> None:
    result = _sweep(
        tmp_path,
        [
            {"metric": "area_mean", "direction": "minimize", "threshold": None},
            {"metric": "count", "direction": "maximize", "threshold": None},
        ],
    )

    assert result["ok"] is True
    assert result["selection"]["best"]["candidate_index"] == 2
    ranking = result["selection"]["ranking"]
    assert [item["index"] for item in ranking] == [2, 1, 3]
    assert [item["rank"] for item in ranking] == [1, 2, 3]
    assert result["selection"]["objectives"]["mode"] == "declared"
    assert result["selection"]["objectives"]["items"][0]["metric"] == "area_mean"
    stored = json.loads((Path(result["evidence"]["dir"]) / "sweep.json").read_text("utf-8"))
    assert stored["selection"]["ranking"] == ranking


def test_omitted_objectives_keep_legacy_selection(tmp_path: Path) -> None:
    result = _sweep(tmp_path, None)

    assert result["selection"]["best"]["candidate_index"] == 1
    assert result["selection"]["objectives"]["mode"] == "legacy"
    assert result["selection"]["basis"] == "exploration"


# ---------------------------------------------------------------------------
# 切片 2：声明校验（公开工具入口）
# ---------------------------------------------------------------------------


def _tool_ctx(tmp_path: Path) -> Any:
    from halcon_mcp.runtime import tools as runtime_tools

    return runtime_tools.RuntimeToolContext(
        controller=_PlanController({}), runs_dir=tmp_path / "runs"
    )


def test_unknown_metric_is_rejected_with_allowed_metrics(tmp_path: Path) -> None:
    from halcon_mcp.runtime import tools as runtime_tools

    payload = runtime_tools.sweep_parameters(
        _tool_ctx(tmp_path),
        str(tmp_path / "coin.hdev"),
        {"DynOffset": {"values": [5]}},
        objectives=[{"metric": "area_sum", "direction": "maximize", "threshold": None}],
        include_overlay=False,
        evidence_dir=str(tmp_path / "sweep"),
    )

    assert payload["ok"] is False
    error = payload["error"]
    assert error["code"] == "invalid_request"
    assert error["field"] == "objectives[0].metric"
    assert "area_mean" in payload["allowed_metrics"]
    assert "area_sum" not in payload["allowed_metrics"]


def test_bad_threshold_types_are_rejected(tmp_path: Path) -> None:
    from halcon_mcp.runtime import tools as runtime_tools

    for bad in (True, "10", float("nan")):
        payload = runtime_tools.sweep_parameters(
            _tool_ctx(tmp_path),
            str(tmp_path / "coin.hdev"),
            {"DynOffset": {"values": [5]}},
            objectives=[{"metric": "count", "direction": "maximize", "threshold": bad}],
            include_overlay=False,
            evidence_dir=str(tmp_path / "sweep"),
        )
        assert payload["ok"] is False, bad
        assert payload["error"]["field"] == "objectives[0].threshold"
        assert "NaN" not in json.dumps(payload)


def test_threshold_boundary_is_inclusive_and_does_not_rank(tmp_path: Path) -> None:
    result = _sweep(
        tmp_path,
        [{"metric": "count", "direction": "maximize", "threshold": 3}],
    )

    ranking = result["selection"]["ranking"]
    per_metric = {item["index"]: item["per_metric"][0] for item in ranking}
    assert per_metric[1]["value"] == 3.0 and per_metric[1]["met"] is True
    assert per_metric[2]["value"] == 2.0 and per_metric[2]["met"] is False
    # 阈值不参与排序：count 最大者仍排第一，达标与否另列在 constraints
    assert ranking[0]["index"] == 1
    constraint = result["selection"]["constraints"][0]
    assert constraint["satisfied_by"] == [1]
    assert constraint["violated_by"] == [2, 3]


# ---------------------------------------------------------------------------
# 切片 3：无效候选、稳定并列与 compare_runs 一致契约
# ---------------------------------------------------------------------------


def test_invalid_candidates_rank_after_valid_and_all_invalid_gives_null_best(
    tmp_path: Path,
) -> None:
    plan = {
        3.0: {"areas": [1000]},
        5.0: {"areas": []},  # 空结果：area_mean 缺失
        7.0: {"status": "failed", "failure": "program_syntax"},
    }
    result = _run_with_objectives(
        tmp_path,
        plan,
        [3, 5, 7],
        [{"metric": "area_mean", "direction": "maximize", "threshold": None}],
    )

    ranking = result["selection"]["ranking"]
    assert [item["index"] for item in ranking] == [1, 2, 3]
    assert [item["valid"] for item in ranking] == [True, False, False]
    reasons = {item["index"]: (item["invalid_reason"] or {}).get("kind") for item in ranking}
    assert reasons[2] == "missing"
    assert reasons[3] == "run_failed"
    assert _best(result) == 1

    empty = _run_with_objectives(
        tmp_path,
        {5.0: {"areas": []}, 7.0: {"status": "failed"}},
        [5, 7],
        [{"metric": "area_mean", "direction": "maximize", "threshold": None}],
    )
    selection = empty["selection"]
    assert selection["best"] is None
    assert selection["best_index"] is None
    assert selection["valid_count"] == 0
    assert "没有可排序的最优候选" in selection["best_note"]


def _run_with_objectives(
    tmp_path: Path,
    plan: dict[float, dict[str, Any]],
    values: list[int],
    objectives: list[dict[str, Any]],
) -> dict[str, Any]:
    request = sweep_mod.SweepRequest(
        script=Path("coin.hdev"),
        grid={"DynOffset": {"values": values}},
        stop_on_pass=False,
        evidence_dir=tmp_path,
        include_overlay=False,
    )
    request.objectives = parse_objectives(objectives)
    return sweep_mod.run_sweep(_PlanController(plan), request)


def _best(result: dict[str, Any]) -> int:
    """``selection.best`` 只保证是某个候选条目的副本，这里只取序号。"""
    return int((result["selection"]["best"] or {}).get("candidate_index") or 0)


def test_equal_objective_values_tie_break_on_candidate_index(tmp_path: Path) -> None:
    result = _sweep(
        tmp_path,
        [{"metric": "count", "direction": "maximize", "threshold": None}],
    )

    ranking = result["selection"]["ranking"]
    assert [item["index"] for item in ranking][:2] == [1, 2]
    assert result["selection"]["tie_break"] == "candidate_index 升序"


def test_compare_runs_uses_same_objectives_contract(tmp_path: Path) -> None:
    runs_dir = tmp_path / "runs"
    _write_run(runs_dir, "run_small", areas=[900, 900])
    _write_run(runs_dir, "run_large", areas=[1500, 1500, 1500])
    request = sweep_mod.CompareRequest(
        run_ids=("run_small", "run_large"),
        objectives=parse_objectives(
            [{"metric": "area_mean", "direction": "minimize", "threshold": 1000}]
        ),
    )
    result = sweep_mod.compare_runs(_PlanController({}), request, runs_dir=runs_dir)

    assert result["selection"]["objectives"]["mode"] == "declared"
    assert result["selection"]["best_index"] == 1
    assert result["selection"]["stable_index"] == ["run_small", "run_large"]
    constraint = result["selection"]["constraints"][0]
    assert constraint["satisfied_by"] == [1]
    assert constraint["violated_by"] == [2]
    assert result["summary"]["acceptance"] == result["summary"]["acceptance"]


def _square(index: int, row: int, column: int) -> ec.Shape:
    runs = [[row + offset, column, column + 20] for offset in range(20)]
    return ec.shape_from_runs(index, runs)


def _write_run(runs_dir: Path, run_id: str, *, areas: list[float]) -> None:
    run_dir = runs_dir / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    shapes = [_square(index, 10 + index * 40, 10) for index in range(len(areas))]
    (run_dir / "shapes.json").write_text(
        json.dumps(
            {
                "run_id": run_id,
                "count": len(shapes),
                "shapes": [shape.as_dict(include_runs=True) for shape in shapes],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (run_dir / "run.json").write_text(
        json.dumps(
            {
                "run_id": run_id,
                "status": "ok",
                "exit_status": 0,
                "source_unchanged": True,
                "inputs": [],
                "variables": {
                    "CoinCount": {"items": [len(areas)], "length": 1},
                    "Area": {"items": areas, "length": len(areas)},
                    "Row": {"items": [0.0] * len(areas), "length": len(areas)},
                    "Column": {"items": [0.0] * len(areas), "length": len(areas)},
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


# ---------------------------------------------------------------------------
# 切片 4：compare 的公开工具入口与 Runtime MCP 工具 schema
# ---------------------------------------------------------------------------


def test_compare_tool_accepts_objectives_and_rejects_unknown_metric(tmp_path: Path) -> None:
    from halcon_mcp.runtime import tools as runtime_tools

    runs_dir = tmp_path / "runs"
    _write_run(runs_dir, "run_small", areas=[900, 900])
    _write_run(runs_dir, "run_large", areas=[1500, 1500, 1500])
    ctx = runtime_tools.RuntimeToolContext(controller=_PlanController({}), runs_dir=runs_dir)

    payload = runtime_tools.compare_runs(
        ctx,
        ["run_small", "run_large"],
        objectives=[{"metric": "area_mean", "direction": "minimize", "threshold": None}],
    )
    assert payload["selection"]["best_run_id"] == "run_small"
    assert payload["selection"]["stable_index"] == ["run_small", "run_large"]

    rejected = runtime_tools.compare_runs(
        ctx,
        ["run_small", "run_large"],
        objectives=[{"metric": "area_sum", "direction": "minimize", "threshold": None}],
    )
    assert rejected["ok"] is False
    assert rejected["error"]["code"] == "invalid_request"
    assert "area_mean" in rejected["allowed_metrics"]


def test_runtime_mcp_tool_schema_exposes_objectives(tmp_path: Path) -> None:
    import asyncio

    from halcon_mcp.server.runtime_mcp_server import create_server

    server = create_server(_tool_ctx(tmp_path))
    schemas = {tool.name: tool.input_schema for tool in asyncio.run(server.list_tools())}
    for tool_name in ("sweep_parameters", "compare_runs"):
        assert "objectives" in schemas[tool_name]["properties"], tool_name


def test_non_finite_surfaces_are_invalid_and_json_safe(tmp_path: Path) -> None:
    from halcon_mcp.runtime.objectives import evaluate_candidate

    # 回执侧不会出现 NaN/Inf：回执与落盘都用 allow_nan=False 序列化。这里守住
    # 落盘路径的 JSON 安全，再用目标求值直接覆盖非有限与类型错误的分类分支。
    result = _run_with_objectives(
        tmp_path,
        {3.0: {"areas": [1000]}, 5.0: {"areas": [1.0]}},
        [3, 5],
        [{"metric": "area_max", "direction": "minimize", "threshold": None}],
    )
    evidence = Path(result["evidence"]["dir"]) / "sweep.json"
    stored = json.loads(evidence.read_text("utf-8"), parse_constant=_no_constants)
    assert stored["selection"]["ranking"]

    objectives = parse_objectives(
        [{"metric": "area_max", "direction": "minimize", "threshold": None}]
    )
    non_finite = evaluate_candidate(1, objectives, lambda metric: (float("inf"), None))
    assert non_finite.valid is False
    assert non_finite.invalid_reason["kind"] == "non_finite"
    assert "inf" in non_finite.invalid_reason["message"]
    wrong_type = evaluate_candidate(1, objectives, lambda metric: ("12", None))
    assert wrong_type.invalid_reason["kind"] == "wrong_type"
    nan_value = evaluate_candidate(1, objectives, lambda metric: (float("nan"), None))
    assert nan_value.invalid_reason["kind"] == "non_finite"
    not_applicable = evaluate_candidate(1, objectives, lambda metric: (None, "non_applicable"))
    assert not_applicable.invalid_reason["kind"] == "non_applicable"
    missing = evaluate_candidate(1, objectives, lambda metric: (None, None))
    assert missing.invalid_reason["kind"] == "missing"


def _no_constants(token: str) -> Any:
    raise ValueError(f"落盘证据含非 JSON 常量: {token}")


def test_ranking_is_deterministic_across_runs(tmp_path: Path) -> None:
    """同一固定输入的两次 sweep：排序、约束与最优序号逐字段相等（可复算）。"""
    plan = {
        3.0: {"areas": [2000, 2000, 2000]},
        5.0: {"areas": [1200, 800]},
        7.0: {"areas": [2200]},
    }
    objectives = [
        {"metric": "area_mean", "direction": "minimize", "threshold": 1100},
        {"metric": "count", "direction": "maximize", "threshold": None},
    ]
    first = _run_with_objectives(tmp_path / "a", plan, [3, 5, 7], objectives)
    second = _run_with_objectives(tmp_path / "b", plan, [3, 5, 7], objectives)

    for key in ("ranking", "constraints", "best_index", "valid_count", "tie_break"):
        assert first["selection"][key] == second["selection"][key], key
    assert [item["index"] for item in first["selection"]["ranking"]] == [2, 1, 3]


# ---------------------------------------------------------------------------
# 切片 5：协调者复核的反例（超大整数、显式三字段、规范 metric）
# ---------------------------------------------------------------------------

_HUGE = 10**400


def test_huge_integer_threshold_is_structured_rejection(tmp_path: Path) -> None:
    from halcon_mcp.runtime import tools as runtime_tools

    payload = runtime_tools.sweep_parameters(
        _tool_ctx(tmp_path),
        str(tmp_path / "coin.hdev"),
        {"DynOffset": {"values": [5]}},
        objectives=[{"metric": "count", "direction": "maximize", "threshold": _HUGE}],
        include_overlay=False,
        evidence_dir=str(tmp_path / "sweep"),
    )

    assert payload["ok"] is False
    assert payload["error"]["code"] == "invalid_request"
    assert payload["error"]["field"] == "objectives[0].threshold"


def test_huge_integer_measurement_is_invalid_candidate(tmp_path: Path) -> None:
    from halcon_mcp.runtime.objectives import evaluate_candidate

    objectives = parse_objectives(
        [{"metric": "count", "direction": "maximize", "threshold": None}]
    )
    evaluation = evaluate_candidate(1, objectives, lambda metric: (_HUGE, None))

    assert evaluation.valid is False
    assert evaluation.invalid_reason["kind"] == "non_finite"
    json.dumps(evaluation.invalid_reason, allow_nan=False)


def test_objective_requires_explicit_threshold_key(tmp_path: Path) -> None:
    from halcon_mcp.runtime import tools as runtime_tools

    payload = runtime_tools.sweep_parameters(
        _tool_ctx(tmp_path),
        str(tmp_path / "coin.hdev"),
        {"DynOffset": {"values": [5]}},
        objectives=[{"metric": "count", "direction": "maximize"}],
        include_overlay=False,
        evidence_dir=str(tmp_path / "sweep"),
    )

    assert payload["ok"] is False
    assert payload["error"]["code"] == "invalid_request"
    assert payload["error"]["field"] == "objectives[0].threshold"


def test_metric_must_be_exact_snake_case(tmp_path: Path) -> None:
    from halcon_mcp.runtime import tools as runtime_tools

    for bad in ("Count", " area_mean", "Area_Mean"):
        payload = runtime_tools.sweep_parameters(
            _tool_ctx(tmp_path),
            str(tmp_path / "coin.hdev"),
            {"DynOffset": {"values": [5]}},
            objectives=[{"metric": bad, "direction": "maximize", "threshold": None}],
            include_overlay=False,
            evidence_dir=str(tmp_path / "sweep"),
        )
        assert payload["ok"] is False, bad
        assert payload["error"]["field"] == "objectives[0].metric"
        assert "count" in payload["allowed_metrics"]


def test_precision_and_coverage_are_disclosed_separately(tmp_path: Path) -> None:
    """AC4：排名、约束与正式精度分别披露；两入口覆盖块同形同口径。"""
    sweep = _sweep(
        tmp_path,
        [{"metric": "count", "direction": "maximize", "threshold": 2}],
    )
    selection = sweep["selection"]
    assert selection["precision"]["acceptance"] == "exploration"
    assert selection["precision"]["affected_by_ranking"] is False
    assert selection["objective_coverage"]["candidates_total"] == 3
    assert selection["objective_coverage"]["candidates_not_run"] == 0
    assert selection["objective_precision_note"]

    runs_dir = tmp_path / "runs"
    _write_run(runs_dir, "run_small", areas=[900, 900])
    _write_run(runs_dir, "run_large", areas=[1500, 1500, 1500])
    request = sweep_mod.CompareRequest(
        run_ids=("run_small", "missing_run", "run_large"),
        objectives=parse_objectives(
            [{"metric": "area_mean", "direction": "minimize", "threshold": None}]
        ),
    )
    compare = sweep_mod.compare_runs(_PlanController({}), request, runs_dir=runs_dir)
    compare_selection = compare["selection"]
    assert compare_selection["stable_index"] == ["run_small", "missing_run", "run_large"]
    assert compare_selection["stable_index_status"] == ["loaded", "unavailable", "loaded"]
    coverage = compare_selection["objective_coverage"]
    assert coverage["candidates_total"] == 3 and coverage["candidates_not_run"] == 1
    assert coverage["note"] == "未运行的候选（预算/提前结束）不进入排序；裁剪事实见 budget 与 stop_reason"
    assert set(coverage) == set(sweep["selection"]["objective_coverage"])
    assert compare_selection["precision"]["affected_by_ranking"] is False


def test_two_entries_agree_on_area_precision() -> None:
    """同一批已落盘测量，两入口对 area_* 给出同一目标值。

    sweep 取条目里的 area_*（与 run.json 同源于同一舍入），compare 从原始
    ``areas`` 复算；两者必须逐位相等，不能一个用展示值、一个用原始值。
    """
    from halcon_mcp.runtime.sweep import _compare_metric_reader, _sweep_metric_reader

    raw_areas = [1000.0, 2000.0, 3000.0]
    entry = {
        "area_min": min(raw_areas),
        "area_max": max(raw_areas),
        "area_mean": round(sum(raw_areas) / len(raw_areas), 3),
    }
    compare_record = {"areas": raw_areas, "area_mean": entry["area_mean"]}
    compare_read = _compare_metric_reader(compare_record, {"geometry": {}})

    for metric in ("area_min", "area_max", "area_mean"):
        assert _sweep_metric_reader(entry, None)(metric)[0] == compare_read(metric)[0], metric


def test_sweep_does_not_write_shapes_json_into_cwd(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """无真实 run_dir 时候选不得把 shapes.json 写到当前工作目录。"""
    workdir = tmp_path / "cwd"
    workdir.mkdir()
    monkeypatch.chdir(workdir)
    result = _sweep(tmp_path, [{"metric": "count", "direction": "maximize", "threshold": None}])

    assert result["ok"] is True
    assert not (workdir / "shapes.json").exists()


def test_compare_keeps_run_alignment_when_a_run_is_missing(tmp_path: Path) -> None:
    """协调者复现：中间 run 无法加载时，排名序号与 best_run_id 不能错位。"""
    runs_dir = tmp_path / "runs"
    _write_run(runs_dir, "run_a", areas=[1500, 1500])
    _write_run(runs_dir, "run_c", areas=[900, 900])
    request = sweep_mod.CompareRequest(
        run_ids=("run_a", "run_missing", "run_c"),
        objectives=parse_objectives(
            [{"metric": "area_mean", "direction": "minimize", "threshold": None}]
        ),
    )
    result = sweep_mod.compare_runs(_PlanController({}), request, runs_dir=runs_dir)

    ranking = result["selection"]["ranking"]
    # run_missing 不参与排序；排名里的 index 必须映射到正确的 run。
    assert result["selection"]["best_run_id"] == "run_c"
    by_index = {item["index"]: item for item in ranking}
    assert sorted(by_index) == [1, 3]
    assert by_index[1]["run_id"] == "run_a"
    assert by_index[3]["run_id"] == "run_c"
    assert [item["rank"] for item in ranking] == [1, 2]


def test_compare_with_leading_missing_run_keeps_request_positions(tmp_path: Path) -> None:
    """协调者反例：缺失 run 位于首位时，best_index 必须指向请求序号而非压缩序号。"""
    runs_dir = tmp_path / "runs"
    _write_run(runs_dir, "run_ok", areas=[1500, 1500, 1500, 1500])
    request = sweep_mod.CompareRequest(
        run_ids=("run_missing", "run_ok"),
        objectives=parse_objectives(
            [{"metric": "count", "direction": "maximize", "threshold": None}]
        ),
    )
    result = sweep_mod.compare_runs(_PlanController({}), request, runs_dir=runs_dir)

    selection = result["selection"]
    assert selection["stable_index"] == ["run_missing", "run_ok"]
    assert selection["stable_index"][selection["best_index"] - 1] == selection["best_run_id"]
    assert selection["best_index"] == 2
    assert selection["best_run_id"] == "run_ok"
    assert [item["index"] for item in selection["ranking"]] == [2]
    # 无阈值时 constraints 为空（阈值才是约束，目标本身不产生约束）。
    assert selection["constraints"] == []


def test_compare_maps_duplicate_run_ids_by_occurrence(tmp_path: Path) -> None:
    """协调者复现：同一 run_id 出现两次，序号按每次出现的位置，不能互相覆盖。"""
    runs_dir = tmp_path / "runs"
    _write_run(runs_dir, "same", areas=[1500, 1500])
    request = sweep_mod.CompareRequest(
        run_ids=("same", "same"),
        objectives=parse_objectives(
            [{"metric": "count", "direction": "maximize", "threshold": None}]
        ),
    )
    result = sweep_mod.compare_runs(_PlanController({}), request, runs_dir=runs_dir)

    selection = result["selection"]
    ranking = selection["ranking"]
    assert [item["index"] for item in ranking] == [1, 2]
    assert [item["rank"] for item in ranking] == [1, 2]
    assert [item["run_id"] for item in ranking] == ["same", "same"]
    # 两项测量完全相同：并列时取请求中的第一次出现。
    assert selection["best_index"] == 1
    assert selection["best_run_id"] == "same"


def test_compare_duplicate_run_ids_with_gap_keep_positions(tmp_path: Path) -> None:
    """重复 run_id 与缺失 run 同时出现：序号仍按每次出现的位置，不被合并。"""
    runs_dir = tmp_path / "runs"
    _write_run(runs_dir, "same", areas=[1200, 1200, 1200])
    _write_run(runs_dir, "other", areas=[800, 800])
    request = sweep_mod.CompareRequest(
        run_ids=("same", "run_missing", "same", "other"),
        objectives=parse_objectives(
            [{"metric": "count", "direction": "minimize", "threshold": None}]
        ),
    )
    result = sweep_mod.compare_runs(_PlanController({}), request, runs_dir=runs_dir)

    selection = result["selection"]
    ranking = selection["ranking"]
    # run_missing 占位 2，两次 same 分别占 1 与 3；count 升序排序。
    assert [item["index"] for item in ranking] == [4, 1, 3]
    assert [item["run_id"] for item in ranking] == ["other", "same", "same"]
    assert [item["rank"] for item in ranking] == [1, 2, 3]
    # 两次 same 测量并列：按请求中的出现位置（1 在 3 前）决定先后。
    assert selection["best_index"] == 4
    assert selection["best_run_id"] == "other"
    assert selection["stable_index"] == ["same", "run_missing", "same", "other"]
    assert selection["stable_index_status"] == [
        "loaded",
        "unavailable",
        "loaded",
        "loaded",
    ]


def test_duplicate_metric_constraints_follow_objective_positions(tmp_path: Path) -> None:
    """协调者复现：同一 metric 以不同阈值声明两次，约束按目标位置各自汇总。"""
    result = _sweep(
        tmp_path,
        [
            {"metric": "count", "direction": "maximize", "threshold": 3},
            {"metric": "count", "direction": "maximize", "threshold": 9},
        ],
    )

    assert result["ok"] is True
    constraints = result["selection"]["constraints"]
    # 候选 count：offset=3 → 3，offset=5 → 2，offset=7 → 1。
    assert constraints[0]["threshold"] == 3
    assert constraints[0]["satisfied_by"] == [1]
    assert constraints[0]["violated_by"] == [2, 3]
    assert constraints[1]["threshold"] == 9
    assert constraints[1]["satisfied_by"] == []
    assert constraints[1]["violated_by"] == [1, 2, 3]
    per_metric = {item["index"]: item["per_metric"] for item in result["selection"]["ranking"]}
    assert [m["met"] for m in per_metric[1]] == [True, False]
    assert [m["met"] for m in per_metric[2]] == [False, False]


def test_duplicate_metric_constraints_through_compare(tmp_path: Path) -> None:
    """公开 compare：同一 metric 两阈值，同样按目标位置给出各自的约束结果。"""
    from halcon_mcp.runtime import tools as runtime_tools

    runs_dir = tmp_path / "runs"
    _write_run(runs_dir, "run_three", areas=[900, 900, 900])
    _write_run(runs_dir, "run_one", areas=[900])
    result = runtime_tools.compare_runs(
        runtime_tools.RuntimeToolContext(controller=_PlanController({}), runs_dir=runs_dir),
        ["run_three", "run_one"],
        objectives=[
            {"metric": "count", "direction": "maximize", "threshold": 1},
            {"metric": "count", "direction": "maximize", "threshold": 2},
        ],
    )

    assert result["ok"] is True, result.get("error")
    constraints = result["selection"]["constraints"]
    assert constraints[0]["satisfied_by"] == [1, 2]
    assert constraints[0]["violated_by"] == []
    assert constraints[1]["satisfied_by"] == [1]
    assert constraints[1]["violated_by"] == [2]


def test_declared_objectives_without_golden_do_not_deny_ranking(tmp_path: Path) -> None:
    """Spec 复核：声明目标但无 Golden 时，说明不得再写「不声称某个参数最优」。"""
    result = _sweep(tmp_path, [{"metric": "count", "direction": "maximize", "threshold": None}])

    selection = result["selection"]
    assert selection["best"] is not None
    assert selection["precision"]["acceptance"] == "exploration"
    assert "不声称某个参数最优" not in selection["precision"]["note"]
    assert "不构成精度验收" in selection["precision"]["note"]
    assert "不构成正式空间精度结论" in selection["objective_precision_note"]
    # legacy 请求保持既有文案不变。
    legacy = _sweep(tmp_path, None)
    assert "不声称某个参数最优" in legacy["selection"]["precision"]["note"]


def test_compare_legacy_with_duplicate_run_ids_keeps_rank_key_best(tmp_path: Path) -> None:
    """未声明目标时：重复 run_id 仍按出现位置给 legacy 序号，rank_key 兜底取第一次出现。"""
    runs_dir = tmp_path / "runs"
    _write_run(runs_dir, "same", areas=[1500, 1500])
    request = sweep_mod.CompareRequest(run_ids=("same", "run_missing", "same"))
    result = sweep_mod.compare_runs(_PlanController({}), request, runs_dir=runs_dir)

    selection = result["selection"]
    assert selection["objectives"]["mode"] == "legacy"
    assert selection["ranking"] == []
    assert selection["stable_index"] == ["same", "run_missing", "same"]
    legacy = selection["legacy"]
    assert legacy["basis"] == "rank_key"
    # 两次 same 的 rank_key 完全相同，兜底按位置取第一次出现。
    assert legacy["best"]["candidate_index"] == 1
    assert legacy["best"]["run_id"] == "same"


def test_compare_tool_keeps_duplicate_run_ids_by_occurrence(tmp_path: Path) -> None:
    """公开入口：tools.compare_runs 保留重复 ID，序号按每次出现映射。"""
    from halcon_mcp.runtime import tools as runtime_tools

    runs_dir = tmp_path / "runs"
    _write_run(runs_dir, "same", areas=[1500, 1500])
    ctx = runtime_tools.RuntimeToolContext(controller=_PlanController({}), runs_dir=runs_dir)
    result = runtime_tools.compare_runs(
        ctx,
        ["same", "same"],
        objectives=[{"metric": "count", "direction": "maximize", "threshold": None}],
    )

    assert result["ok"] is True, result.get("error")
    selection = result["selection"]
    assert [item["index"] for item in selection["ranking"]] == [1, 2]
    assert [item["run_id"] for item in selection["ranking"]] == ["same", "same"]
    assert selection["best_index"] == 1
    assert selection["best_run_id"] == "same"
