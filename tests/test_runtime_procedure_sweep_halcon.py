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

import pytest

from halcon_mcp.runtime import contract, controller
from halcon_mcp.runtime import tools as runtime_tools
from halcon_mcp.runtime.contract import RunRequest, SampleSpec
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


def test_procedure_sweep_diagnoses_bad_inputs_and_load_failures(
    runtime: controller.RuntimeController, tmp_path: Path
) -> None:
    ctx = _ctx(runtime)
    library = _procedure_library(tmp_path / "procs")

    # 1) 缺图标输入：Procedure 调用时 Worker 报告失败，候选进表并保留。
    missing = runtime_tools.sweep_parameters(
        ctx,
        str(library),
        {"Offset": {"values": [5]}},
        parameters={"MinArea": 900},
        output_mapping=CUSTOM_MAPPING,
        object_name="Coins",
        include_overlay=False,
        evidence_dir=str(tmp_path / "ev-missing"),
    )
    # 候选失败照样进表；整批 ``ok`` 按既有语义只反映「是否发生身份冲突」。
    assert missing["entries"][0]["status"] == contract.STATUS_FAILED
    assert missing["entries"][0]["failure"]
    assert missing["candidates_run"] == 1

    # 2) 控制输入类型错误：HALCON 拒绝字符串送到数值参数，诊断留在条目里。
    wrong_type = runtime_tools.sweep_parameters(
        ctx,
        str(library),
        {"Offset": {"values": [5]}},
        parameters={"MinArea": "big"},
        iconic_inputs={"Image": str(COIN_IMAGE)},
        output_mapping=CUSTOM_MAPPING,
        object_name="Coins",
        include_overlay=False,
        evidence_dir=str(tmp_path / "ev-type"),
    )
    assert wrong_type["entries"][0]["status"] == contract.STATUS_FAILED
    assert wrong_type["entries"][0]["failure"]

    # 3) 维度错误：Offset 传一个数组。文档明确只接受标量，执行前结构化拒绝。
    with pytest.raises(contract.ContractError) as bad_dim:
        RunRequest(
            script=library,
            parameters={"Offset": [1, 2], "MinArea": 900},
            iconic_inputs={"Image": COIN_IMAGE},
            outputs=("FoundCount",),
            sample=SampleSpec(limit=8, mode="items"),
        )
    assert "Offset" in str(bad_dim.value) and "list" in str(bad_dim.value)

    # 4) 过程加载失败：库里没有这个过程名。
    missing_proc = runtime.run(
        RunRequest(
            script=library,
            procedure="no_such_procedure",
            parameters={"Offset": 5, "MinArea": 900},
            iconic_inputs={"Image": COIN_IMAGE},
            outputs=("FoundCount",),
            sample=SampleSpec(limit=8, mode="items"),
        )
    )
    assert missing_proc["status"] != contract.STATUS_OK
    assert missing_proc["failure"], missing_proc


# ---------------------------------------------------------------------------
# 公开边界：单次运行与实验工具上的结构化诊断（协调者裁决：不以异常存在笼统通过）
# ---------------------------------------------------------------------------


def test_procedure_sweep_public_diagnostics_for_missing_image(
    runtime: controller.RuntimeController, tmp_path: Path
) -> None:
    # 路径不存在：构造请求时就按字段拒绝，明确 code/kind/field，且不启动 Worker。
    absent = tmp_path / "absent.png"
    with pytest.raises(contract.ContractError) as missing_file:
        RunRequest(
            script=_procedure_library(tmp_path / "procs"),
            parameters={"Offset": 5, "MinArea": 900},
            iconic_inputs={"Image": absent},
            outputs=("FoundCount",),
            sample=SampleSpec(limit=8, mode="items"),
        )
    assert missing_file.value.kind == "input_missing"
    assert missing_file.value.field == "iconic_inputs.Image"
    assert str(absent) in str(missing_file.value)


def test_procedure_sweep_public_diagnostics_for_missing_iconic_param(
    runtime: controller.RuntimeController, tmp_path: Path
) -> None:
    """Procedure 声明了 Image 输入却没给：调用在执行阶段失败，并保留流程位置。"""
    result = runtime_tools.run_hdevelop(
        _ctx(runtime),
        str(_procedure_library(tmp_path / "procs")),
        procedure="proc_sweep_coins",
        parameters={"Offset": 5, "MinArea": 900},
        outputs=["FoundCount"],
    )
    assert result["ok"] is False
    failure = result["failure"]
    assert failure["kind"] not in ("", contract.KIND_UNKNOWN)
    assert failure["error_code"] is not None
    assert failure["procedure"]


def test_procedure_sweep_public_diagnostics_for_bad_types_and_dimension(
    tmp_path: Path,
) -> None:
    library = _procedure_library(tmp_path / "procs")
    # 维度错误：Offset 给数组 → 执行前的结构化拒绝（ContractError 在 RunRequest 构造时）。
    with pytest.raises(contract.ContractError) as bad_dim:
        RunRequest(
            script=library,
            parameters={"Offset": [1, 2], "MinArea": 900},
            iconic_inputs={"Image": COIN_IMAGE},
            outputs=("FoundCount",),
            sample=SampleSpec(limit=8, mode="items"),
        )
    assert "Offset" in str(bad_dim.value) and "list" in str(bad_dim.value)


def test_procedure_sweep_public_diagnostics_for_missing_procedure(
    runtime: controller.RuntimeController, tmp_path: Path
) -> None:
    ctx = _ctx(runtime)
    result = runtime_tools.run_hdevelop(
        ctx,
        str(_procedure_library(tmp_path / "procs")),
        procedure="no_such_procedure",
        parameters={"Offset": 5, "MinArea": 900},
        iconic_inputs={"Image": str(COIN_IMAGE)},
        outputs=["FoundCount"],
    )
    assert result["ok"] is False
    assert result["failure"]["kind"] not in ("", contract.KIND_UNKNOWN)
