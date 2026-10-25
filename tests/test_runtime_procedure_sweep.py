"""Ticket #6：Procedure 输入驱动的参数实验（公开 ``sweep_parameters`` / ``compare_runs`` 面）。

四条验收事实在这里守住（不需要 HALCON 绑定）：

1. ``sweep_parameters`` 复用 ``run_hdevelop`` 的 ``procedure`` / ``parameters`` /
   ``iconic_inputs`` 契约，并按 ``RunRequest.targets_procedure`` 判定模式；
2. 固定 ``parameters`` 与 ``grid`` 是两部分：grid 只搜索、固定值每个候选都送入，
   重名、main 模式误用、与 ``base_constants`` 同传都返回结构化诊断，不静默忽略；
3. 结果与历史保留固定输入、候选 effective parameters、procedure 与真实
   ``applied_iconic_inputs``，``source=iconic_input`` 只来自 Worker 回执；
4. 既有 main 常量实验与单次运行请求逐字段不变。

真实 HALCON 外部 Procedure 部分在 ``tests/test_runtime_procedure_sweep_halcon.py``。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from halcon_mcp.runtime import tools as runtime_tools

# ---------------------------------------------------------------------------
# 假控制器：记录每个候选真正发给 Worker 的 RunRequest
# ---------------------------------------------------------------------------


class _RecordingController:
    def __init__(self, outputs: dict[str, Any] | None = None) -> None:
        self.outputs = outputs or {
            "CoinCount": {"items": [1], "length": 1},
            "Area": {"items": [100], "length": 1},
            "Row": {"items": [10.0], "length": 1},
            "Column": {"items": [20.0], "length": 1},
        }
        self.ran: list[Any] = []

    def run(self, request: Any, *, cancel_event: Any = None) -> dict[str, Any]:
        self.ran.append(request)
        procedures = dict(request.parameters)
        return {
            "ok": True,
            "run_id": f"run_proc_{len(self.ran):03d}",
            "status": "ok",
            "exit_status": 0,
            "mode": "procedure" if request.targets_procedure else "program",
            "duration_ms": 1.0,
            "halcon_version": "24.11.1.0",
            "script": str(request.script),
            "script_sha256": "a" * 64,
            "executed_script_sha256": "a" * 64,
            "constants_applied": {},
            "constants_skipped": {},
            "inputs": [
                {
                    "path": str(path),
                    "exists": True,
                    "sha256": "f" * 64,
                    "sha256_before": "f" * 64,
                    "source": "iconic_input",
                }
                for path in request.iconic_inputs.values()
            ],
            "object_refs": {"iconic": list(request.capture_iconic)},
            "variables": self.outputs,
            "applied_parameters": procedures,
            "applied_iconic_inputs": {
                name: str(path.resolve()) for name, path in request.iconic_inputs.items()
            },
            "source_unchanged": True,
            "run_dir": str(Path("tmp") / "runs" / f"run_proc_{len(self.ran):03d}"),
        }

    def experiment(self, action: str, payload: Any, *, run_id: str, **_: Any) -> dict[str, Any]:
        if action == "shapes":
            return {"ok": True, "count": 0, "shapes": []}
        return {"ok": False, "error": {"kind": "invalid_request", "message": action}}


@pytest.fixture()
def image(tmp_path: Path) -> Path:
    path = tmp_path / "coin.png"
    path.write_bytes(b"not really a png")
    return path


@pytest.fixture()
def lib(tmp_path: Path) -> Path:
    path = tmp_path / "detect.hdvp"
    path.write_text("<hdevelop/>", encoding="utf-8")
    return path


def _ctx(tmp_path: Path, controller: _RecordingController) -> Any:
    return runtime_tools.RuntimeToolContext(
        controller=controller, runs_dir=tmp_path / "runs"
    )


def _sweep(ctx: Any, **kwargs: Any) -> dict[str, Any]:
    params = {"script": str(kwargs.pop("script")), "grid": {"DynOffset": {"values": [1, 2]}}}
    params.update(kwargs)
    return runtime_tools.sweep_parameters(ctx, **params)


# ---------------------------------------------------------------------------
# 切片 1：Procedure 模式确实走 Procedure 路径，且固定 parameters 逐个送入
# ---------------------------------------------------------------------------


def test_sweep_procedure_inputs_reach_each_candidate(tmp_path: Path, lib: Path, image: Path) -> None:
    controller = _RecordingController()
    result = _sweep(
        _ctx(tmp_path, controller),
        script=lib,
        procedure="detect",
        parameters={"MinArea": 50, "NumLevels": 3},
        iconic_inputs={"Image": str(image)},
    )

    assert result["ok"] is True
    assert len(controller.ran) == 2
    sent = [(r.procedure, dict(r.parameters)) for r in controller.ran]
    assert sent == [
        ("detect", {"MinArea": 50, "NumLevels": 3, "DynOffset": 1}),
        ("detect", {"MinArea": 50, "NumLevels": 3, "DynOffset": 2}),
    ]
    assert all(r.targets_procedure for r in controller.ran)
    assert [dict(r.iconic_inputs) for r in controller.ran] == [{"Image": image}] * 2
    # Procedure 路径不再改写常量：固定值走输入参数，不走隔离副本。
    assert [dict(r.constants) for r in controller.ran] == [{}, {}]


# ---------------------------------------------------------------------------
# 切片 2：固定输入与搜索网格的组合校验（错误必须先于任何执行）
# ---------------------------------------------------------------------------


def _hdev(tmp_path: Path) -> Path:
    path = tmp_path / "coin.hdev"
    path.write_text("<hdevelop/>", encoding="utf-8")
    return path


def test_sweep_rejects_grid_name_also_given_as_fixed_parameter(
    tmp_path: Path, lib: Path, image: Path
) -> None:
    controller = _RecordingController()
    result = _sweep(
        _ctx(tmp_path, controller),
        script=lib,
        procedure="detect",
        parameters={"DynOffset": 5},
        iconic_inputs={"Image": str(image)},
    )

    assert result["ok"] is False
    assert result["error"]["code"] == "parameter_conflict"
    assert result["error"]["field"] == "grid.DynOffset"
    # 校验在启动 Worker 之前完成：一个候选都不跑，也不产生证据目录。
    assert controller.ran == []
    assert "sweep_id" not in result


def test_sweep_rejects_parameters_on_main_program(tmp_path: Path) -> None:
    controller = _RecordingController()
    result = _sweep(_ctx(tmp_path, controller), script=_hdev(tmp_path), parameters={"MinArea": 10})

    assert result["ok"] is False
    assert result["error"]["code"] == "parameters_require_procedure"
    assert result["error"]["field"] == "parameters"
    assert "constants" in result["error"]["message"]
    assert controller.ran == []


def test_sweep_rejects_iconic_inputs_on_main_program(tmp_path: Path, image: Path) -> None:
    controller = _RecordingController()
    result = _sweep(
        _ctx(tmp_path, controller),
        script=_hdev(tmp_path),
        iconic_inputs={"Image": str(image)},
    )

    assert result["ok"] is False
    assert result["error"]["code"] == "iconic_inputs_require_procedure"
    assert result["error"]["field"] == "iconic_inputs"
    assert controller.ran == []


def test_sweep_rejects_base_constants_in_procedure_mode(tmp_path: Path, lib: Path, image: Path) -> None:
    controller = _RecordingController()
    result = _sweep(
        _ctx(tmp_path, controller),
        script=lib,
        procedure="detect",
        parameters={"MinArea": 50},
        iconic_inputs={"Image": str(image)},
        base_constants={"MeanMaskSize": 7},
    )

    assert result["ok"] is False
    assert result["error"]["code"] == "base_constants_require_main"
    assert result["error"]["field"] == "base_constants"
    assert controller.ran == []


def test_sweep_rejects_missing_input_image(tmp_path: Path, lib: Path) -> None:
    controller = _RecordingController()
    missing = tmp_path / "absent.png"
    result = _sweep(
        _ctx(tmp_path, controller),
        script=lib,
        procedure="detect",
        iconic_inputs={"Image": str(missing)},
    )

    assert result["ok"] is False
    # 缺图走请求校验：code 与 kind 同为 input_missing，字段指向具体图标输入名。
    assert result["error"]["code"] == "input_missing"
    assert result["error"]["kind"] == "input_missing"
    assert result["error"]["field"] == "iconic_inputs.Image"
    assert "absent.png" in result["error"]["message"]
    assert controller.ran == []


# ---------------------------------------------------------------------------
# 切片 3：结果与历史保留固定输入、effective parameters 与真实图标输入
# ---------------------------------------------------------------------------


def test_sweep_receipt_discloses_procedure_inputs_and_effective_parameters(
    tmp_path: Path, lib: Path, image: Path
) -> None:
    controller = _RecordingController()
    result = _sweep(
        _ctx(tmp_path, controller),
        script=lib,
        procedure="detect",
        parameters={"MinArea": 50},
        iconic_inputs={"Image": str(image)},
    )

    assert result["mode"] == "procedure"
    assert result["procedure"] == "detect"
    assert result["parameters"] == {"MinArea": 50}
    assert result["iconic_inputs"] == {"Image": str(image)}
    assert [e["effective_parameters"] for e in result["entries"]] == [
        {"MinArea": 50, "DynOffset": 1},
        {"MinArea": 50, "DynOffset": 2},
    ]
    # 搜索维度仍是 grid 本身；固定值不混进 grid 展开。
    assert result["grid"] == {"DynOffset": [1, 2]}
    entry = result["entries"][0]
    assert entry["applied_iconic_inputs"] == {"Image": str(image.resolve())}
    assert [item["source"] for item in entry["input_images"]] == ["iconic_input"]
    dumped = json.loads((Path(result["evidence"]["dir"]) / "sweep.json").read_text(encoding="utf-8"))
    assert dumped["procedure"] == "detect"
    assert dumped["entries"][0]["effective_parameters"] == {"MinArea": 50, "DynOffset": 1}


def test_sweep_main_mode_discloses_no_procedure_inputs(tmp_path: Path) -> None:
    controller = _RecordingController()
    result = _sweep(_ctx(tmp_path, controller), script=_hdev(tmp_path))

    assert result["mode"] == "program"
    assert result["procedure"] is None
    assert result["parameters"] == {}
    assert result["iconic_inputs"] == {}
    assert result["entries"][0]["effective_parameters"] == {}
    assert [dict(r.constants) for r in controller.ran] == [{"DynOffset": 1}, {"DynOffset": 2}]


def test_compare_runs_marks_procedure_iconic_input_as_source(tmp_path: Path) -> None:
    runs_dir = tmp_path / "runs"
    for run_id in ("run_a", "run_b"):
        run_dir = runs_dir / run_id
        run_dir.mkdir(parents=True)
        (run_dir / "run.json").write_text(
            json.dumps(
                {
                    "run_id": run_id,
                    "status": "ok",
                    "mode": "procedure",
                    "script": str(tmp_path / "detect.hdvp"),
                    "procedure": "detect",
                    "inputs": [
                        {
                            "path": "coin.png",
                            "exists": True,
                            "sha256": "f" * 64,
                            "sha256_before": "f" * 64,
                            "source": "iconic_input",
                        }
                    ],
                    "request": {
                        "procedure": "detect",
                        "parameters": {"MinArea": 50},
                        "iconic_inputs": {"Image": "coin.png"},
                        "mapping_declared": False,
                    },
                    "variables": {"CoinCount": {"items": [1], "length": 1}},
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (run_dir / "shapes.json").write_text(
            json.dumps({"run_id": run_id, "count": 0, "shapes": []}), encoding="utf-8"
        )

    result = runtime_tools.compare_runs(
        _ctx(tmp_path, _RecordingController()), ["run_a", "run_b"]
    )

    first = result["runs"][0]
    assert first["mode"] == "procedure"
    assert first["procedure"] == "detect"  # run.json 顶层记录的执行过程名
    assert first["parameters"] == {"MinArea": 50}
    assert first["iconic_inputs"] == {"Image": "coin.png"}


# ---------------------------------------------------------------------------
# 切片 4：公开 MCP 工具 schema 暴露 Procedure 输入
# ---------------------------------------------------------------------------


def test_runtime_mcp_sweep_schema_exposes_procedure_inputs(tmp_path: Path) -> None:
    pytest.importorskip("mcp")
    import asyncio

    from halcon_mcp.server.runtime_mcp_server import create_server

    server = create_server(_ctx(tmp_path, _RecordingController()))
    schemas = {tool.name: tool.input_schema for tool in asyncio.run(server.list_tools())}
    props = schemas["sweep_parameters"]["properties"]

    # 可选参数在 schema 里是 anyOf[T, null]：只要两种分支里出现了目标类型即可。
    def _kinds(spec: dict[str, Any]) -> set[str]:
        return {branch.get("type") for branch in spec.get("anyOf", [spec])}

    assert "string" in _kinds(props["procedure"])
    assert "object" in _kinds(props["parameters"])
    assert "object" in _kinds(props["iconic_inputs"])
    assert props["iconic_inputs"]["anyOf"][0]["additionalProperties"] == {"type": "string"}


# ---------------------------------------------------------------------------
# 返修（review-r1 Spec/Standards）：历史记录不反推执行事实
# ---------------------------------------------------------------------------


def test_compare_runs_does_not_guess_procedure_for_legacy_record(tmp_path: Path) -> None:
    runs_dir = tmp_path / "runs"
    for run_id in ("run_a", "run_b"):
        run_dir = runs_dir / run_id
        run_dir.mkdir(parents=True)
        # 旧记录只有执行模式，没有 procedure 字段：可能显式调了非 stem 的过程名。
        (run_dir / "run.json").write_text(
            json.dumps(
                {
                    "run_id": run_id,
                    "status": "ok",
                    "mode": "procedure",
                    "script": str(tmp_path / "lib.hdvp"),
                    "variables": {"CoinCount": {"items": [0], "length": 1}},
                    "inputs": [],
                }
            ),
            encoding="utf-8",
        )
        (run_dir / "shapes.json").write_text(
            json.dumps({"run_id": run_id, "count": 0, "shapes": []}), encoding="utf-8"
        )

    result = runtime_tools.compare_runs(
        _ctx(tmp_path, _RecordingController()), ["run_a", "run_b"]
    )

    assert result["runs"][0]["procedure"] is None
    assert result["runs"][0]["mode"] == "procedure"


@pytest.mark.parametrize(
    ("case", "overrides", "kind", "field"),
    [
        (
            "missing_image",
            {"iconic_inputs": {"Image": "ABSENT"}},
            "input_missing",
            "iconic_inputs.Image",
        ),
        (
            "parameter_conflict",
            {"parameters": {"DynOffset": 3}},
            "parameter_conflict",
            "grid.DynOffset",
        ),
    ],
)
def test_sweep_rejects_procedure_input_errors_before_evidence_dir(
    tmp_path: Path, lib: Path, case: str, overrides: dict[str, Any], kind: str, field: str
) -> None:
    """Procedure 输入组合错误在任何落盘副作用之前拒绝（证据目录与所有权标记都不留下）。"""
    controller = _RecordingController()
    evidence = tmp_path / "evidence"
    kwargs: dict[str, Any] = {"script": lib, "procedure": "detect"}
    kwargs.update(overrides)
    if case == "missing_image":
        kwargs["iconic_inputs"] = {"Image": str(tmp_path / "absent.png")}
    result = _sweep(_ctx(tmp_path, controller), evidence_dir=str(evidence), **kwargs)

    assert result["ok"] is False
    assert result["error"]["kind"] == kind
    assert result["error"]["field"] == field
    assert result["error"]["code"] == result["error"]["kind"]
    assert not evidence.exists()
    assert controller.ran == []
