"""Ticket #6：真实 HALCON 24.11 的外部 Procedure 参数实验（T02）。

运行方式（借用独立 Runtime 环境的 site-packages，不改产品依赖）::

    PYTHONPATH=".venv-runtime/Lib/site-packages" \\
        .venv/Scripts/python.exe -m pytest tests/test_runtime_procedure_sweep_halcon.py -q

覆盖 Issue #6 的四条实跑事实（公开 ``sweep_parameters`` 入口，真实 Worker）：

1. Procedure 的**控制输入**（Offset / MinArea）与 **iconic 输入**（Image）确实影响
   实际测量：控制输入改变检出数量；换一张图改变数量与几何；
2. 自定义输出映射贯穿真实执行与实验表；
3. 缺输入、类型错误、维度错误、过程加载/调用失败都有准确诊断；
4. 实验前后原程序、过程库与图像 SHA-256 不变；输入身份与来源随结果留存。
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any

import pytest

from halcon_mcp.runtime import contract, controller
from halcon_mcp.runtime import tools as runtime_tools
from halcon_mcp.writers.hdevelop import (
    BodyItem,
    Parameter,
    ProcedureSpec,
    render_procedure,
)

pytest.importorskip("halcon")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
# 硬币原图与检测程序被 .gitignore 排除（`*.hdev`、原始素材），因此新工作树里没有
# 这份素材；只读沿用开发机主根的同一份文件（本票契约：主根材料只读）。可用
# ``HALCON_MCP_COIN_ASSETS`` 显式覆盖。
_ASSETS = Path(
    os.environ.get("HALCON_MCP_COIN_ASSETS", "D:/Halcon MCP/halcon test")
)
COIN_IMAGE = _ASSETS / "test img.png"

pytestmark = pytest.mark.skipif(
    not COIN_IMAGE.is_file(),
    reason="缺少硬币原图（设置 HALCON_MCP_COIN_ASSETS 指向含 test img.png 的目录）",
)
EXPECTED_COUNT = 16
PROCEDURE_NAME = "proc_sweep_coins"
# 自定义命名：引擎只认四个角色，变量名由调用方声明（Ticket #5 / 本票贯穿验证）。
CUSTOM_MAPPING = {
    "count": "FoundCount",
    "areas": "FoundArea",
    "rows": "FoundRow",
    "columns": "FoundColumn",
}


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture(scope="module")
def runtime(tmp_path_factory: pytest.TempPathFactory) -> controller.RuntimeController:
    base = tmp_path_factory.mktemp("ticket6-halcon")
    config = controller.RuntimeWorkerConfig(home=base / "home", work_dir=base / "work")
    ctl = controller.RuntimeController(config)
    yield ctl
    ctl.close()


def _procedure_library(assets: Path, name: str = PROCEDURE_NAME) -> Path:
    """外部过程库：Image 是图标输入，Offset/MinArea 是控制输入。"""
    spec = ProcedureSpec(
        name=name,
        parameters=(
            Parameter("Image", "iconic", "in"),
            Parameter("Offset", "ctrl", "in"),
            Parameter("MinArea", "ctrl", "in"),
            Parameter("Coins", "iconic", "out"),
            Parameter("FoundCount", "ctrl", "out"),
            Parameter("FoundArea", "ctrl", "out"),
            Parameter("FoundRow", "ctrl", "out"),
            Parameter("FoundColumn", "ctrl", "out"),
        ),
        body=(
            BodyItem("comment", "Ticket #6：外部 Procedure，控制/图标输入 + 自定义输出"),
            BodyItem("statement", "mean_image (Image, MeanImage, 51, 51)"),
            BodyItem(
                "statement",
                "dyn_threshold (Image, MeanImage, RegionDyn, Offset, 'dark')",
            ),
            BodyItem("statement", "closing_circle (RegionDyn, RegionClosed, 2.0)"),
            BodyItem("statement", "fill_up (RegionClosed, RegionFilled)"),
            BodyItem("statement", "opening_circle (RegionFilled, RegionOpened, 1.0)"),
            BodyItem("statement", "connection (RegionOpened, ConnectedRegions)"),
            BodyItem(
                "statement",
                "select_shape (ConnectedRegions, Coins, 'area', 'and', MinArea, 1800)",
            ),
            BodyItem("statement", "count_obj (Coins, FoundCount)"),
            BodyItem("statement", "area_center (Coins, FoundArea, FoundRow, FoundColumn)"),
            BodyItem("statement", "return ()"),
        ),
    )
    assets.mkdir(parents=True, exist_ok=True)
    library = assets / f"{name}.hdvp"
    library.write_text(render_procedure(spec), encoding="utf-8", newline="\n")
    return library


def _uint8_image(path: Path, rows: int, columns: int, value: int) -> Path:
    """生成一张无纹理的 uint8 灰图（HALCON 原生格式）。"""
    import halcon as ha

    image = ha.gen_image_const("byte", columns, rows)
    image = ha.gen_image_proto(image, value)
    ha.write_image(image, "png", 0, str(path))
    return path


def _ctx(runtime: controller.RuntimeController) -> runtime_tools.RuntimeToolContext:
    return runtime_tools.RuntimeToolContext(
        controller=runtime, runs_dir=runtime.config.resolved_runs_dir()
    )


def test_procedure_sweep_control_and_iconic_inputs_change_measurements(
    runtime: controller.RuntimeController, tmp_path: Path
) -> None:
    library = _procedure_library(tmp_path / "procs")
    lib_sha = _sha(library)
    image_sha = _sha(COIN_IMAGE)
    # Offset 是要搜索的控制输入（12 一定比 5 少，M9 实测），MinArea 是每个候选
    # 都送出的固定控制输入；两者分开验证「固定输入 + 搜索网格」的组合。
    result = runtime_tools.sweep_parameters(
        _ctx(runtime),
        str(library),
        {"Offset": {"values": [12, 5]}},
        parameters={"MinArea": 900},
        iconic_inputs={"Image": str(COIN_IMAGE)},
        output_mapping=CUSTOM_MAPPING,
        object_name="Coins",
        stop_on_pass=False,
        max_runs=4,
        include_overlay=False,
        evidence_dir=str(tmp_path / "evidence"),
        input_paths=[str(COIN_IMAGE)],
    )

    assert result["ok"] is True, result.get("error")
    assert result["mode"] == "procedure"
    assert result["procedure"] == PROCEDURE_NAME
    assert result["parameters"] == {"MinArea": 900}
    assert result["iconic_inputs"] == {"Image": str(COIN_IMAGE)}
    counts = {entry["parameters"]["Offset"]: entry["count"] for entry in result["entries"]}
    # 控制输入真实影响测量：Offset=12 少于 16，Offset=5 检出全部 16（M9 实测基线）。
    assert counts[12] < counts[5]
    assert counts[5] == EXPECTED_COUNT
    assert [entry["effective_parameters"]["MinArea"] for entry in result["entries"]] == [900, 900]
    # 自定义输出映射贯穿到真实执行：四个角色都从自定义命名读出。
    for entry in result["entries"]:
        assert entry["output_mapping"] == CUSTOM_MAPPING
        assert entry["output_diagnostic"] is None
        assert len(entry["centers"]) == entry["count"]
    # 输入身份与来源随结果留存：只有 Worker 回执确认的 iconic 输入才算绑定。
    entry = result["entries"][-1]
    assert entry["applied_iconic_inputs"] == {"Image": str(COIN_IMAGE.resolve())}
    bound = [
        item for item in entry["input_images"] if item["source"] == contract.INPUT_SOURCE_ICONIC
    ]
    assert [item["sha256"] for item in bound] == [image_sha]
    # 原程序、过程库与图像在实验前后指纹不变（过程库不走隔离副本改写）。
    assert _sha(library) == lib_sha
    assert _sha(COIN_IMAGE) == image_sha
    assert result["source_integrity"]["unchanged"] is True

    # 换一张图：iconic 输入真实影响几何（数量与中心都变）。
    blank = _uint8_image(tmp_path / "elsewhere.png", 300, 300, 128)
    other = runtime_tools.sweep_parameters(
        _ctx(runtime),
        str(library),
        {"Offset": {"values": [5]}},
        parameters={"MinArea": 900},
        iconic_inputs={"Image": str(blank)},
        output_mapping=CUSTOM_MAPPING,
        object_name="Coins",
        stop_on_pass=False,
        include_overlay=False,
        evidence_dir=str(tmp_path / "evidence-blank"),
    )
    assert other["ok"] is True, other.get("error")
    other_entry = other["entries"][0]
    assert other_entry["count"] == 0
    assert other_entry["count"] <= EXPECTED_COUNT
    assert other_entry["input_images"][0]["sha256"] == _sha(blank)


# ---------------------------------------------------------------------------
# 公开边界：全部经公开 ``sweep_parameters`` 的结构化诊断（协调者裁决：不以异常存在笼统通过）
# ---------------------------------------------------------------------------


def _sweep_once(
    ctx: runtime_tools.RuntimeToolContext,
    library: Path,
    tmp_path: Path,
    *,
    grid: dict[str, Any] | None = None,
    **overrides: Any,
) -> dict[str, Any]:
    """公开 ``sweep_parameters`` 请求：单候选，返回完整回执（不吞任何字段）。"""
    kwargs: dict[str, Any] = {
        "parameters": {"MinArea": 900},
        "iconic_inputs": {"Image": str(COIN_IMAGE)},
        "output_mapping": CUSTOM_MAPPING,
        "object_name": "Coins",
        "include_overlay": False,
        "evidence_dir": str(tmp_path / "evidence"),
    }
    kwargs.update(overrides)
    return runtime_tools.sweep_parameters(
        ctx, str(library), grid or {"Offset": {"values": [5]}}, **kwargs
    )


def test_procedure_sweep_public_diagnostics_for_missing_image(
    runtime: controller.RuntimeController, tmp_path: Path
) -> None:
    """缺输入文件：公开请求返回 ``input_missing`` + 字段定位，且不启动任何候选。

    （``run_hdevelop`` 对同一情况仍报既有的 ``invalid_argument``，本票不改其形状。）
    """
    absent = tmp_path / "absent.png"
    result = _sweep_once(
        _ctx(runtime),
        _procedure_library(tmp_path / "procs"),
        tmp_path,
        iconic_inputs={"Image": str(absent)},
    )

    assert result["ok"] is False
    # 执行前由请求校验拒绝：code 与 kind 同值，并带字段定位（跑前不产生候选）。
    assert result["error"]["code"] == "input_missing"
    assert result["error"]["kind"] == "input_missing"
    assert result["error"]["field"] == "iconic_inputs.Image"
    assert str(absent) in result["error"]["message"]
    assert not (tmp_path / "evidence").exists()


def test_procedure_sweep_public_diagnostics_for_missing_iconic_param(
    runtime: controller.RuntimeController, tmp_path: Path
) -> None:
    """Procedure 声明了 Image 输入却没给：候选失败进表，错误码与流程位置来自真实回执。"""
    result = _sweep_once(
        _ctx(runtime),
        _procedure_library(tmp_path / "procs"),
        tmp_path,
        iconic_inputs={},
    )

    entry = result["entries"][0]
    assert entry["status"] == contract.STATUS_FAILED
    assert entry["failure"] == "input_not_initialized"
    assert entry["failure_message"].startswith("HDevEngine error #21060")
    assert "Image" in entry["failure_message"]
    # 失败候选同样带真实错误码与流程位置（不是只有「失败了」三个字）。
    detail = entry["failure_detail"]
    assert detail["kind"] == "input_not_initialized"
    assert detail["error_code"] == 21060
    # HALCON 报的是执行包装器 main 的调用位置；当前 XML 只包含
    # proc_sweep_coins Procedure，无法可靠反推出 main 的 XML 物理行号。
    # #38 要求按实际 Procedure 定位，未知位置明确 unresolved。
    assert detail["procedure"] == "main"
    assert detail["body_line"] == 1
    assert detail["physical_line"] is None
    assert detail["statement"] is None
    assert len(detail["errors"]) == 1
    assert detail["errors"][0]["resolved"] is False
    assert detail["errors"][0]["reason"] == "procedure_not_found"
    assert entry["run_id"]
    assert result["candidates_run"] == 1


def test_procedure_sweep_public_diagnostics_for_bad_types_and_dimension(
    runtime: controller.RuntimeController, tmp_path: Path
) -> None:
    library = _procedure_library(tmp_path / "procs")
    ctx = _ctx(runtime)

    # 类型错误：字符串送到数值控制输入，HALCON 在调用阶段拒绝，候选进表。
    wrong_type = _sweep_once(ctx, library, tmp_path, parameters={"MinArea": "big"})
    type_entry = wrong_type["entries"][0]
    assert type_entry["status"] == contract.STATUS_FAILED
    assert type_entry["failure"] == "operator_param"  # HALCON 的参数类型错误
    assert type_entry["failure_detail"]["error_code"] is not None
    assert type_entry["run_id"]

    # 维度错误：grid 给出数组，公开请求在执行前按字段拒绝，不产生候选。
    wrong_dim = _sweep_once(
        ctx, library, tmp_path, grid={"Offset": {"values": [[1, 2]]}}
    )
    assert wrong_dim["ok"] is False
    # 执行前由实验请求校验拒绝（实测 code=invalid_request），消息定位到具体字段。
    assert wrong_dim["error"]["code"] == "invalid_request"
    assert "grid[Offset]" in wrong_dim["error"]["message"]
    assert "entries" not in wrong_dim


def test_procedure_sweep_public_diagnostics_for_expired_reference(
    runtime: controller.RuntimeController, tmp_path: Path
) -> None:
    """Procedure 运行产出对象引用后，该引用释放/Worker 重启后的公开诊断准确，后续候选不启动。

    复用既有对象生命周期契约（``release_runtime_objects`` / Worker 重启），
    ``iconic_inputs`` 维持路径输入，不新增对象引用输入能力。
    """
    library = _procedure_library(tmp_path / "procs")
    ctx = _ctx(runtime)
    first = _sweep_once(ctx, library, tmp_path)
    assert first["ok"] is True, first.get("error")
    entry = first["entries"][0]
    assert entry["status"] == contract.STATUS_OK
    run_id = entry["run_id"]

    # 实验产生的对象引用可用。
    alive = runtime_tools.inspect_runtime(ctx, run_id, object_ref="Coins")
    assert alive.get("ok") is True, alive

    released = runtime_tools.release_runtime_objects(ctx, run_id)
    assert released["ok"] is True, released
    expired = runtime_tools.inspect_runtime(ctx, run_id, object_ref="Coins")
    assert expired["ok"] is False
    assert expired["status"] == "expired"
    assert expired["reason"] == "released"

    # 同一 Worker 上的第二个 run：旧引用仍是 released，新引用可用。
    second = _sweep_once(ctx, library, tmp_path)
    assert second["ok"] is True
    second_run = second["entries"][0]["run_id"]
    still_released = runtime_tools.inspect_runtime(ctx, run_id, object_ref="Coins")
    assert still_released["reason"] == "released"
    assert runtime_tools.inspect_runtime(ctx, second_run, object_ref="Coins").get("ok") is True
    runtime._kill()
    # Worker 真的重建后，新旧引用都必须变成 worker_restarted（而非笼统失败）。
    assert runtime.ensure_worker() is not None
    restarted = runtime_tools.inspect_runtime(ctx, second_run, object_ref="Coins")
    assert restarted["ok"] is False
    assert restarted["status"] == "expired"
    assert restarted["reason"] == "worker_restarted"


def test_procedure_sweep_public_diagnostics_for_missing_procedure(
    runtime: controller.RuntimeController, tmp_path: Path
) -> None:
    result = _sweep_once(
        _ctx(runtime),
        _procedure_library(tmp_path / "procs"),
        tmp_path,
        procedure="no_such_procedure",
    )

    # 过程加载/调用失败发生在 Worker 里：候选进表并保留真实失败原因与流程位置。
    # 实测 HALCON 24.11 对未知过程名报参数查找失败（param_not_found），不是崩溃；
    # 不得把它改写成「产品拒绝」，也不得笼统判「有异常即通过」。
    assert result["ok"] is True  # 整批 ok 只反映身份冲突，见运行条目
    entry = result["entries"][0]
    assert entry["status"] == contract.STATUS_FAILED
    assert entry["failure"] == "param_not_found"
    # HALCON 报 #4 且不给 procedure/body 位置：如实为 null，不编造位置。
    detail = entry["failure_detail"]
    assert detail["error_code"] == 4
    assert detail["error_type"] == "HDevEngineError"
    assert entry["failure_message"].startswith("HDevEngine error #4")
    assert detail["body_line"] is None and detail["physical_line"] is None
    assert entry["run_id"]
