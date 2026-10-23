"""M9：真实 HALCON 的 Runtime 端到端测试（本机没有绑定则整体 SKIP）。

运行方式（借用独立 Runtime 环境的 site-packages，不改产品依赖）::

    PYTHONPATH=".venv-runtime/Lib/site-packages" \
        .venv/Scripts/python.exe -m pytest tests/test_runtime_halcon.py -q

为什么 Worker 仍用 Runtime 解释器：``halcon`` 只装在 ``.venv-runtime``，而
``PYTHONPATH`` 只是让**测试进程**能 importorskip；Worker 子进程由控制器按
``find_worker_python`` 选解释器，两者互不影响。

覆盖 T9-1（正常/非法脚本、只读源文件）与 T9-3（DynOffset=12→5 枚、
DynOffset=5→16 枚并返回面积与中心）。T9-2 的进程级行为由
``tests/test_runtime_controller.py`` 的假 Worker 覆盖（不需要 HALCON）。
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from halcon_mcp.runtime import controller
from halcon_mcp.runtime.contract import (
    KIND_INPUT_MISSING,
    KIND_PROGRAM_FORMAT,
    KIND_PROGRAM_SYNTAX,
    STATUS_OK,
    ContractError,
    RunRequest,
    SampleSpec,
    ValidateRequest,
)

pytest.importorskip("halcon")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
COIN_SCRIPT = PROJECT_ROOT / "halcon test" / "detect_coins.hdev"
COIN_IMAGE = PROJECT_ROOT / "halcon test" / "test img.png"
EXPECTED_COUNT = 16
EXPECTED_COUNT_OFFSET12 = 5
EXPECTED_AREA_RANGE = (1592, 1740)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture(scope="module")
def runtime(tmp_path_factory: pytest.TempPathFactory) -> controller.RuntimeController:
    base = tmp_path_factory.mktemp("m9-halcon")
    config = controller.RuntimeWorkerConfig(home=base / "home", work_dir=base / "work")
    ctl = controller.RuntimeController(config)
    yield ctl
    ctl.close()


def test_coin_script_exists_and_hash_is_recorded() -> None:
    assert COIN_SCRIPT.is_file(), f"缺少硬币回归基线: {COIN_SCRIPT}"
    assert COIN_IMAGE.is_file(), f"缺少硬币测试图: {COIN_IMAGE}"


def test_validate_real_program(runtime: controller.RuntimeController) -> None:
    result = runtime.validate(ValidateRequest(script=COIN_SCRIPT))
    assert result["status"] == STATUS_OK
    assert result["ok"] is True
    assert result["halcon_version"].startswith("24.11")
    assert "main" in result["procedures"]


def test_validate_rejects_plain_text_and_reports_syntax_error(
    runtime: controller.RuntimeController, workdir: Path
) -> None:
    plain = workdir / "plain.hdev"
    plain.write_text("read_image (Image, 'x')\n", encoding="utf-8")
    plain_result = runtime.validate(ValidateRequest(script=plain))
    assert plain_result["status"] == "failed"
    assert plain_result["failure"]["kind"] == KIND_PROGRAM_FORMAT
    assert plain_result["failure"]["error_code"] == 4

    syntax = workdir / "syntax.hdev"
    syntax.write_text(
        "<?xml version='1.0' encoding='utf-8'?>\n"
        '<hdevelop file_version="1.2" halcon_version="24.11.1.0">\n'
        '  <procedure name="main">\n    <interface />\n    <body>\n'
        "      <c>* c1</c>\n      <l>A := 1</l>\n      <l>B := )(</l>\n"
        "    </body>\n"
        '    <docu id="main"><parameters /></docu>\n'
        "  </procedure>\n</hdevelop>\n",
        encoding="utf-8",
    )
    syntax_result = runtime.validate(ValidateRequest(script=syntax))
    assert syntax_result["status"] == "failed"
    assert syntax_result["failure"]["kind"] == KIND_PROGRAM_SYNTAX
    # HALCON 报的 line 是 body 节点序号（含注释），不是物理行号。
    assert syntax_result["failure"]["body_line"] == 3
    assert syntax_result["failure"]["physical_line"] == 8
    assert syntax_result["failure"]["statement"] == "B := )("


def test_missing_input_image_is_attributed_separately(
    runtime: controller.RuntimeController, workdir: Path
) -> None:
    script = workdir / "missing_image.hdev"
    script.write_text(
        "<?xml version='1.0' encoding='utf-8'?>\n"
        '<hdevelop file_version="1.2" halcon_version="24.11.1.0">\n'
        '  <procedure name="main">\n    <interface />\n    <body>\n'
        "      <l>read_image (Image, 'no_such_file.png')</l>\n"
        "    </body>\n"
        '    <docu id="main"><parameters /></docu>\n'
        "  </procedure>\n</hdevelop>\n",
        encoding="utf-8",
    )
    result = runtime.run(RunRequest(script=script, outputs=("Image",)))
    assert result["status"] == "failed"
    assert result["failure"]["kind"] == KIND_INPUT_MISSING
    assert result["failure"]["error_code"] == 5200
    assert result["failure"]["physical_line"] == 6


def test_source_files_unchanged_after_every_run(runtime: controller.RuntimeController) -> None:
    before_script = _sha(COIN_SCRIPT)
    before_image = _sha(COIN_IMAGE)
    runtime.run(RunRequest(script=COIN_SCRIPT, outputs=("CoinCount",)))
    assert _sha(COIN_SCRIPT) == before_script
    assert _sha(COIN_IMAGE) == before_image


@pytest.mark.parametrize(
    ("offset", "expected_count"),
    [(12, EXPECTED_COUNT_OFFSET12), (5, EXPECTED_COUNT)],
)
def test_dyn_offset_changes_coin_count(
    runtime: controller.RuntimeController, offset: int, expected_count: int
) -> None:
    """T9-3：初始 DynOffset=12 检出 5 枚，最终 DynOffset=5 检出 16 枚。"""
    result = runtime.run(
        RunRequest(
            script=COIN_SCRIPT,
            constants={"DynOffset": offset},
            outputs=("CoinCount", "Area", "Row", "Column"),
            sample=SampleSpec(limit=32, mode="items"),
        )
    )
    assert result["status"] == STATUS_OK, result.get("failure")
    assert result["constants_applied"]["DynOffset"]["new_literal"] == str(offset)
    variables = result["variables"]
    assert variables["CoinCount"]["items"] == [expected_count]
    areas = variables["Area"]["items"]
    rows = variables["Row"]["items"]
    columns = variables["Column"]["items"]
    assert len(areas) == expected_count
    assert len(rows) == expected_count
    assert len(columns) == expected_count
    # 中心坐标必须落在图像范围内（300x300），否则说明取错了变量。
    assert all(0 < row < 300 for row in rows)
    assert all(0 < column < 300 for column in columns)


def test_final_parameters_match_expected_area_range(runtime: controller.RuntimeController) -> None:
    result = runtime.run(
        RunRequest(
            script=COIN_SCRIPT,
            constants={"DynOffset": 5},
            outputs=("Area", "Row", "Column"),
            sample=SampleSpec(limit=32, mode="items"),
        )
    )
    areas = result["variables"]["Area"]["items"]
    assert min(areas) == EXPECTED_AREA_RANGE[0]
    assert max(areas) == EXPECTED_AREA_RANGE[1]


def test_missing_variable_is_reported_not_fabricated(runtime: controller.RuntimeController) -> None:
    result = runtime.run(
        RunRequest(script=COIN_SCRIPT, outputs=("CoinCount", "NotAVariable"))
    )
    assert result["status"] == STATUS_OK  # 执行成功，只是变量读不到
    assert result["variables"]["CoinCount"]["items"] == [16]
    assert "NotAVariable" in result["variable_errors"]
    assert "no ctrl variable" in result["variable_errors"]["NotAVariable"]


def test_empty_tuple_is_marked(runtime: controller.RuntimeController, workdir: Path) -> None:
    """T9-1：空 Tuple 必须可区分（不是缺失、不是 0）。"""
    script = workdir / "empty_tuple.hdev"
    script.write_text(
        "<?xml version='1.0' encoding='utf-8'?>\n"
        '<hdevelop file_version="1.2" halcon_version="24.11.1.0">\n'
        '  <procedure name="main">\n    <interface />\n    <body>\n'
        "      <l>Values := []</l>\n"
        "    </body>\n"
        '    <docu id="main"><parameters /></docu>\n'
        "  </procedure>\n</hdevelop>\n",
        encoding="utf-8",
    )
    result = runtime.run(RunRequest(script=script, outputs=("Values",)))
    assert result["status"] == STATUS_OK
    entry = result["variables"]["Values"]
    assert entry["length"] == 0
    assert entry["items"] == []
    assert "空 Tuple" in entry["note"]


def test_missing_script_never_reaches_worker(
    runtime: controller.RuntimeController, workdir: Path
) -> None:
    with pytest.raises(ContractError, match="不存在"):
        runtime.run(RunRequest(script=workdir / "nope.hdev"))


def test_procedure_parameters_take_priority_over_constants(
    runtime: controller.RuntimeController, workdir: Path
) -> None:
    """Procedure 输入参数优先：同一脚本用 parameters 改 Offset 立即改变结果。"""
    from halcon_mcp.writers.hdevelop import (
        BodyItem,
        Parameter,
        ProcedureSpec,
        render_procedure,
    )

    assets = workdir / "procs"
    assets.mkdir(parents=True, exist_ok=True)
    spec = ProcedureSpec(
        name="m9_coin_stats",
        parameters=(
            Parameter("Image", "iconic", "in"),
            Parameter("MinArea", "ctrl", "in"),
            Parameter("Offset", "ctrl", "in"),
            Parameter("Coins", "iconic", "out"),
            Parameter("Count", "ctrl", "out"),
            Parameter("Areas", "ctrl", "out"),
        ),
        body=(
            BodyItem("comment", "M9 procedure：Image 输入 + 控制输入 -> Region/数值输出"),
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
            BodyItem("statement", "count_obj (Coins, Count)"),
            BodyItem("statement", "area_center (Coins, Areas, Rows, Cols)"),
            BodyItem("statement", "return ()"),
        ),
    )
    library = assets / "m9_coin_stats.hdvp"
    library.write_text(render_procedure(spec), encoding="utf-8", newline="\n")

    for offset, expected in ((12, EXPECTED_COUNT_OFFSET12), (5, EXPECTED_COUNT)):
        result = runtime.run(
            RunRequest(
                script=library,
                parameters={"MinArea": 900, "Offset": offset},
                iconic_inputs={"Image": COIN_IMAGE},
                outputs=("Count", "Areas"),
                sample=SampleSpec(limit=32, mode="items"),
            )
        )
        assert result["status"] == STATUS_OK, result.get("failure")
        assert result["mode"] == "procedure"
        assert result["variables"]["Count"]["items"] == [expected], result.get("failure")
        assert len(result["variables"]["Areas"]["items"]) == expected
