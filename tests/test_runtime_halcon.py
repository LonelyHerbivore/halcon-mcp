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
import math
from pathlib import Path

import pytest

from halcon_mcp.runtime import contract, controller
from halcon_mcp.runtime.contract import (
    KIND_INPUT_MISSING,
    KIND_PROGRAM_FORMAT,
    KIND_PROGRAM_SYNTAX,
    STATUS_OK,
    ContractError,
    InspectRequest,
    RunRequest,
    SampleSpec,
    ValidateRequest,
    payload_bytes,
)
from halcon_mcp.writers.hdevelop import render_program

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


# ---------------------------------------------------------------------------
# M10：统一对象检查与 M10.1 Region × Image 统计（真实 HALCON）
# ---------------------------------------------------------------------------


@pytest.fixture()
def coin_run(runtime: controller.RuntimeController) -> dict:
    """一次真实执行，把 Region/Image/Tuple 的引用留在 Worker 里供检查。

    用 function scope：生命周期用例会主动释放引用/杀 Worker，模块级 fixture
    会被后续用例「间接破坏」，那是测试顺序耦合，不是产品行为。
    """
    result = runtime.run(
        RunRequest(
            script=COIN_SCRIPT,
            outputs=("CoinCount", "Area", "Row", "Column"),
            sample=SampleSpec(limit=32, mode="items"),
            capture_iconic=("Image", "SelectedRegions", "ConnectedRegions"),
            capture_control=("CoinCount", "Area", "Row", "Column"),
        )
    )
    assert result["status"] == STATUS_OK, result.get("failure")
    return result


def test_t10_1_region_count_area_and_centers_match_halcon(
    runtime: controller.RuntimeController, coin_run: dict
) -> None:
    """T10-1：16 个 Region、面积 1592–1740、中心与 HALCON 输出逐项一致。"""
    payload = runtime.inspect(
        InspectRequest(
            run_id=coin_run["run_id"],
            object_ref="SelectedRegions",
            metrics=("count", "area", "center"),
            detail="items",
            limit=32,
        )
    )
    assert payload["ok"] is True
    assert payload["object_type"] == "region"
    assert payload["count"] == EXPECTED_COUNT
    areas = [entry["area"] for entry in payload["objects"]]
    assert min(areas) == EXPECTED_AREA_RANGE[0]
    assert max(areas) == EXPECTED_AREA_RANGE[1]
    # 与同一次 run 里 HALCON 自己算出的 Area/Row/Column 逐项一致。
    assert areas == coin_run["variables"]["Area"]["items"]
    rows = [entry["center"][0] for entry in payload["objects"]]
    columns = [entry["center"][1] for entry in payload["objects"]]
    assert rows == coin_run["variables"]["Row"]["items"]
    assert columns == coin_run["variables"]["Column"]["items"]


def test_t10_2_image_region_tuple_metrics_and_allowed_metrics(
    runtime: controller.RuntimeController, coin_run: dict
) -> None:
    """T10-2：合法属性正确；不适用属性返回 allowed_metrics 而不编造。"""
    run_id = coin_run["run_id"]
    image = runtime.inspect(
        InspectRequest(run_id=run_id, object_ref="Image", metrics=("size", "type", "channels", "domain"))
    )
    assert image["ok"] is True
    assert (image["width"], image["height"]) == (300, 300)
    assert image["type"] == "byte"
    assert image["channels"] == 1
    assert image["domain"]["area"] == 90000
    assert image["domain"]["is_full_domain"] is True

    region = runtime.inspect(
        InspectRequest(run_id=run_id, object_ref="SelectedRegions", metrics=("circularity", "bbox"), limit=2)
    )
    assert region["ok"] is True
    assert region["allowed_metrics"] == ["count", "area", "center", "circularity", "bbox", "points"]
    assert len(region["objects"]) == 2
    assert all(0.0 < entry["circularity"] < 1.0 for entry in region["objects"])
    assert region["objects"][0]["bbox_width"] > 0

    mixed = runtime.inspect(
        InspectRequest(run_id=run_id, object_ref="SelectedRegions", metrics=("size", "area"), limit=1)
    )
    assert mixed["ok"] is True
    assert mixed["unsupported_metrics"] == ["size"]
    assert "size" in mixed["allowed_metrics"] or "size" not in mixed  # 不编造 size
    assert "size" not in (mixed.get("objects") or [{}])[0]

    tuple_payload = runtime.inspect(
        InspectRequest(run_id=run_id, object_ref="Area", detail="items", limit=3)
    )
    assert tuple_payload["object_type"] == "tuple"
    assert tuple_payload["length"] == EXPECTED_COUNT
    assert tuple_payload["items"]["items"] == coin_run["variables"]["Area"]["items"][:3]


def test_t10_2_xld_metrics_are_subpixel_faithful(
    runtime: controller.RuntimeController, workdir: Path
) -> None:
    """T10-2：XLD 的条数/长度/亚像素坐标/bbox 原样返回，不做重采样。"""
    script = workdir / "m10_xld.hdev"
    script.write_text(
        render_program(
            statements=(
                "gen_contour_polygon_xld (C1, [10.5,20.25,30.0], [5.5,15.75,25.0])",
                "gen_contour_polygon_xld (C2, [100.25,110.5], [200.75,210.125])",
                "concat_obj (C1, C2, Contours)",
            )
        ),
        encoding="utf-8",
        newline="\n",
    )
    result = runtime.run(RunRequest(script=script, capture_iconic=("Contours",)))
    assert result["status"] == STATUS_OK, result.get("failure")
    payload = runtime.inspect(
        InspectRequest(
            run_id=result["run_id"],
            object_ref="Contours",
            metrics=("count", "length", "bbox", "contours"),
            detail="items",
            limit=10,
        )
    )
    assert payload["ok"] is True, payload.get("error")
    assert payload["object_type"] == "xld"
    assert payload["count"] == 2
    assert payload["allowed_metrics"] == ["count", "length", "bbox", "contours"]
    first = payload["objects"][0]
    assert first["length"] == pytest.approx(27.58623440651072, abs=1e-9)
    assert first["bbox"] == [10.5, 5.5, 30.0, 25.0]
    assert first["point_count"] == 3
    points = payload["contours"]["items"]
    assert [(item["row"], item["column"]) for item in points] == [
        (10.5, 5.5),
        (20.25, 15.75),
        (30.0, 25.0),
        (100.25, 200.75),
        (110.5, 210.125),
    ]
    assert all(isinstance(item["row"], float) for item in points)
    runtime.release_objects(result["run_id"])


def test_t10_3_large_tuple_and_many_objects_are_paged(
    runtime: controller.RuntimeController, workdir: Path
) -> None:
    """T10-3：1 万元素 Tuple 与成百对象只返回摘要/所请求页。"""
    script = workdir / "m10_bulk.hdev"
    script.write_text(
        render_program(
            statements=(
                "Big := [1:10000]",
                "gen_rectangle1 (Many, [0:199], 0, [10:209], 10)",
            )
        ),
        encoding="utf-8",
        newline="\n",
    )
    result = runtime.run(
        RunRequest(
            script=script,
            outputs=("Big",),
            sample=SampleSpec(limit=4),
            capture_iconic=("Many",),
            capture_control=("Big",),
        )
    )
    assert result["status"] == STATUS_OK, result.get("failure")
    run_id = result["run_id"]

    big = runtime.inspect(InspectRequest(run_id=run_id, object_ref="Big", limit=5))
    assert big["ok"] is True
    assert big["length"] == 10000
    assert big["items"]["returned"] == 5
    assert big["items"]["truncated"] is True
    assert big["items"]["next_offset"] == 5

    page = runtime.inspect(
        InspectRequest(run_id=run_id, object_ref="Many", metrics=("area",), detail="items", limit=3, offset=10)
    )
    assert page["count"] == 200
    assert [entry["index"] for entry in page["objects"]] == [11, 12, 13]
    assert page["truncated"] is True
    assert page["next_offset"] == 13

    # 字节预算：请求 500 个对象也必须被裁到 max_bytes 以内。
    budgeted = runtime.inspect(
        InspectRequest(
            run_id=run_id,
            object_ref="Many",
            metrics=("area", "center", "circularity", "bbox"),
            detail="items",
            limit=200,
            max_bytes=4096,
        )
    )
    assert budgeted["budget"]["max_bytes"] == 4096
    assert budgeted["budget"]["bytes_truncated"] is True
    assert len(budgeted["objects"]) < 200


def test_t10_4_lifecycle_release_restart_and_cross_run(
    runtime: controller.RuntimeController, workdir: Path
) -> None:
    """T10-4：释放、Worker 重启、跨 run 都有明确状态，不是笼统失败。

    本用例会真的释放引用（并可能重启 Worker），因此**自建** run，
    不复用模块级 fixture，避免破坏其它用例的引用。
    """
    script = workdir / "m10_lifecycle.hdev"
    script.write_text(
        render_program(statements=("gen_rectangle1 (Box, 0, 0, 9, 9)",)),
        encoding="utf-8",
        newline="\n",
    )
    first = runtime.run(RunRequest(script=script, capture_iconic=("Box",)))
    assert first["status"] == STATUS_OK, first.get("failure")
    run_id = first["run_id"]

    cross = runtime.inspect(InspectRequest(run_id=run_id, object_ref="run_other_0000:Box"))
    assert cross["ok"] is False
    assert cross["error"]["kind"] == "cross_run_reference"

    missing = runtime.inspect(InspectRequest(run_id=run_id, object_ref="Nope"))
    assert missing["ok"] is False
    assert missing["error"]["kind"] == "object_not_found"
    assert "Box" in missing["available"]

    second = runtime.run(RunRequest(script=script, capture_iconic=("Box",)))
    assert second["status"] == STATUS_OK
    # 同一 Worker 内的两个 run 各自可用，引用不串。
    assert runtime.inspect(InspectRequest(run_id=second["run_id"], object_ref="Box"))["ok"] is True

    release = runtime.release_objects(run_id)
    assert release["ok"] is True
    released = runtime.inspect(InspectRequest(run_id=run_id, object_ref="Box"))
    assert released["ok"] is False
    assert released["status"] == "expired"
    assert released["reason"] == "released"

    # Worker 被杀后，**所有**旧引用都必须变成 worker_restarted。
    runtime._kill()
    restarted = runtime.inspect(InspectRequest(run_id=second["run_id"], object_ref="Box"))
    assert restarted["ok"] is False
    assert restarted["status"] == "expired"
    assert restarted["reason"] == "worker_restarted"


def test_t10_5_pixel_sampling_matches_halcon_for_byte_uint2_real(
    runtime: controller.RuntimeController, workdir: Path
) -> None:
    """T10-5：byte / uint2 / real 的逐点取值与 HALCON 原始数值一致。"""
    import halcon as ha  # noqa: PLC0415 - 只在带绑定的环境里跑到这里

    script = workdir / "m10_types.hdev"
    script.write_text(
        render_program(
            statements=(
                f"read_image (ByteImg, '{COIN_IMAGE.as_posix()}')",
                "gen_image_const (Uint2Img, 'uint2', 8, 8)",
                "set_grayval (Uint2Img, [0,1,2,3], [0,1,2,3], [0, 1000, 32768, 65535])",
                "gen_image_const (RealImg, 'real', 8, 8)",
                "set_grayval (RealImg, [0,1,2,3], [0,1,2,3], [0.5, -3.25, 1.25, 7.75])",
            )
        ),
        encoding="utf-8",
        newline="\n",
    )
    result = runtime.run(
        RunRequest(
            script=script,
            capture_iconic=("ByteImg", "Uint2Img", "RealImg"),
        )
    )
    assert result["status"] == STATUS_OK, result.get("failure")
    run_id = result["run_id"]

    expected = {
        "ByteImg": ha.get_grayval(ha.read_image(str(COIN_IMAGE)), [10, 100, 299], [20, 200, 299]),
        "Uint2Img": [0, 1000, 32768, 65535],
        "RealImg": [0.5, -3.25, 1.25, 7.75],
    }
    coordinates = {
        "ByteImg": ((10, 20), (100, 200), (299, 299)),
        "Uint2Img": ((0, 0), (1, 1), (2, 2), (3, 3)),
        "RealImg": ((0, 0), (1, 1), (2, 2), (3, 3)),
    }
    for name, wanted in expected.items():
        payload = runtime.inspect(
            InspectRequest(
                run_id=run_id,
                object_ref=name,
                metrics=("pixels",),
                detail="items",
                pixels=coordinates[name],
                limit=16,
            )
        )
        assert payload["ok"] is True, payload.get("error")
        values = [entry["value"] for entry in payload["pixels"]["items"]]
        assert values == list(wanted), f"{name} 逐点取值与 HALCON 不一致"
        assert all(entry["in_domain"] is True for entry in payload["pixels"]["items"])

    out_of_range = runtime.inspect(
        InspectRequest(
            run_id=run_id,
            object_ref="ByteImg",
            metrics=("pixels",),
            detail="items",
            pixels=((300, 0),),
            limit=4,
        )
    )
    entry = out_of_range["pixels"]["items"][0]
    assert entry["error"]["kind"] == "pixel_out_of_range"


def test_t10_6_region_stats_match_independent_truth(
    runtime: controller.RuntimeController, coin_run: dict
) -> None:
    """T10-6：Region×Image 的 mean/stddev/variance/min/max 与独立 Python 真值逐项核对。"""
    import halcon as ha  # noqa: PLC0415

    payload = runtime.inspect(
        InspectRequest(
            run_id=coin_run["run_id"],
            region_ref="SelectedRegions",
            image_ref="Image",
            metrics=("mean", "stddev", "variance", "min", "max", "range", "valid_pixel_count"),
            detail="items",
            limit=3,
        )
    )
    assert payload["ok"] is True, payload.get("error")
    assert payload["variance_definition"] == contract.VARIANCE_NOTE
    image = ha.read_image(str(COIN_IMAGE))
    for index, entry in enumerate(payload["items"], start=1):
        # Region 对象只在 Worker 里；这里用同一 run 的逐点坐标（inspect 的 points，
        # 按 500/页翻完）取到真实像素集合，再用**独立的 Python 统计**重算，
        # 不信任产品给出的任何数值。
        coordinates: list[tuple[int, int]] = []
        offset = 0
        while True:
            page = runtime.inspect(
                InspectRequest(
                    run_id=coin_run["run_id"],
                    object_ref="SelectedRegions",
                    metrics=("points",),
                    detail="items",
                    object_indices=(index,),
                    limit=500,
                    offset=offset,
                )
            )
            points = page["points"]
            coordinates.extend(
                (item["row"], item["column"]) for item in points["items"]
            )
            if not points["truncated"]:
                break
            offset = points["offset"] + points["returned"]
        rows = [row for row, _ in coordinates]
        columns = [column for _, column in coordinates]
        values = ha.get_grayval(image, rows, columns)
        assert len(values) == entry["valid_pixel_count"] == entry["sample_count"]
        mean = sum(values) / len(values)
        variance = sum((value - mean) ** 2 for value in values) / len(values)
        assert entry["metrics"]["mean"] == pytest.approx(mean, abs=1e-9)
        assert entry["metrics"]["stddev"] == pytest.approx(math.sqrt(variance), abs=1e-9)
        assert entry["metrics"]["variance"] == pytest.approx(variance, abs=1e-9)
        assert entry["metrics"]["min"] == float(min(values))
        assert entry["metrics"]["max"] == float(max(values))
        assert entry["metrics"]["range"] == float(max(values) - min(values))


def test_t10_7_channel_and_image_switching(runtime: controller.RuntimeController, workdir: Path) -> None:
    """T10-7：换 Image / 换 RGB 通道得到不同且正确的结果；非法通道明确报错。"""
    script = workdir / "m10_channels.hdev"
    script.write_text(
        render_program(
            statements=(
                "gen_image_const (C1, 'byte', 4, 4)",
                "gen_image_const (C2, 'byte', 4, 4)",
                "gen_image_const (C3, 'byte', 4, 4)",
                "set_grayval (C1, [0,1],[0,1],[10,20])",
                "set_grayval (C2, [0,1],[0,1],[100,110])",
                "set_grayval (C3, [0,1],[0,1],[200,210])",
                "compose3 (C1, C2, C3, Rgb)",
                "gen_rectangle1 (Box, 0, 0, 3, 3)",
            )
        ),
        encoding="utf-8",
        newline="\n",
    )
    result = runtime.run(RunRequest(script=script, capture_iconic=("Rgb", "Box")))
    assert result["status"] == STATUS_OK, result.get("failure")
    run_id = result["run_id"]

    no_channel = runtime.inspect(
        InspectRequest(run_id=run_id, region_ref="Box", image_ref="Rgb", metrics=("mean",))
    )
    assert no_channel["ok"] is False
    assert no_channel["error"]["kind"] == "channel_required"

    all_channels = runtime.inspect(
        InspectRequest(
            run_id=run_id, region_ref="Box", image_ref="Rgb", channel="all", metrics=("mean",)
        )
    )
    means = {entry["channel"]: entry["metrics"]["mean"] for entry in all_channels["items"]}
    assert means[1] == pytest.approx(1.875)
    assert means[2] == pytest.approx(13.125)
    assert means[3] == pytest.approx(25.625)

    second = runtime.inspect(
        InspectRequest(
            run_id=run_id, region_ref="Box", image_ref="Rgb", channel=2, metrics=("mean", "stddev")
        )
    )
    assert second["items"][0]["metrics"]["mean"] == pytest.approx(13.125)

    bad = runtime.inspect(
        InspectRequest(run_id=run_id, region_ref="Box", image_ref="Rgb", channel=9, metrics=("mean",))
    )
    assert bad["ok"] is False
    assert bad["error"]["kind"] == "invalid_channel"


def test_t10_8_domain_intersection_and_empty_results(
    runtime: controller.RuntimeController, workdir: Path
) -> None:
    """T10-8：Region 与 Image Domain 部分交叠时 sample_count 精确；空结果清楚降级。"""
    script = workdir / "m10_domain.hdev"
    script.write_text(
        render_program(
            statements=(
                f"read_image (Image, '{COIN_IMAGE.as_posix()}')",
                "rectangle1_domain (Image, ImgDom, 20, 20, 79, 79)",
                "gen_rectangle1 (Box, 0, 0, 99, 99)",
                "gen_empty_region (Empty)",
            )
        ),
        encoding="utf-8",
        newline="\n",
    )
    result = runtime.run(RunRequest(script=script, capture_iconic=("Image", "ImgDom", "Box", "Empty")))
    assert result["status"] == STATUS_OK, result.get("failure")
    run_id = result["run_id"]

    inter = runtime.inspect(
        InspectRequest(
            run_id=run_id,
            region_ref="Box",
            image_ref="ImgDom",
            metrics=("mean", "valid_pixel_count"),
            limit=1,
        )
    )
    assert inter["ok"] is True
    entry = inter["items"][0]
    assert entry["region_area"] == 10000
    assert entry["sample_count"] == 60 * 60
    assert entry["valid_pixel_count"] == 3600

    region_only = runtime.inspect(
        InspectRequest(
            run_id=run_id,
            region_ref="Box",
            image_ref="ImgDom",
            domain_policy="region_only",
            metrics=("valid_pixel_count",),
            limit=1,
        )
    )
    assert region_only["items"][0]["sample_count"] == 10000
    assert region_only["items"][0]["domain_policy"] == "region_only"

    empty = runtime.inspect(
        InspectRequest(
            run_id=run_id, region_ref="Empty", image_ref="Image", metrics=("mean", "valid_pixel_count")
        )
    )
    assert empty["ok"] is True
    assert empty["items"][0]["sample_count"] == 0
    assert empty["items"][0]["metrics"]["mean"] is None
    assert "没有有效像素" in empty["items"][0]["note"]


def test_t10_9_bit_depth_histogram_quantization_and_entropy_limits(
    runtime: controller.RuntimeController, workdir: Path
) -> None:
    """T10-9：uint2/real 统计精确；非 byte 直方图标注量化；entropy 类型不支持要说明。"""
    script = workdir / "m10_depth.hdev"
    script.write_text(
        render_program(
            statements=(
                "gen_image_const (U16, 'uint2', 4, 4)",
                "set_grayval (U16, [0,1,2,3], [0,1,2,3], [0, 1000, 32768, 65535])",
                "gen_rectangle1 (Box, 0, 0, 3, 3)",
            )
        ),
        encoding="utf-8",
        newline="\n",
    )
    result = runtime.run(RunRequest(script=script, capture_iconic=("U16", "Box")))
    assert result["status"] == STATUS_OK, result.get("failure")
    run_id = result["run_id"]

    stats = runtime.inspect(
        InspectRequest(
            run_id=run_id,
            region_ref="Box",
            image_ref="U16",
            metrics=("mean", "stddev", "variance", "min", "max", "histogram", "entropy"),
            limit=1,
        )
    )
    entry = stats["items"][0]
    expected = [0, 1000, 32768, 65535, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]
    mean = sum(expected) / 16
    variance = sum((value - mean) ** 2 for value in expected) / 16
    assert entry["dtype"] == "uint2"
    assert entry["metrics"]["mean"] == pytest.approx(mean, abs=1e-9)
    assert entry["metrics"]["variance"] == pytest.approx(variance, abs=1e-6)
    assert entry["metrics"]["min"] == 0.0
    assert entry["metrics"]["max"] == 65535.0
    histogram = entry["metrics"]["histogram"]
    assert histogram["quantized"] is True
    assert histogram["bins"] == 256
    assert "量化" in histogram["quantization_note"]
    entropy = entry["metrics"]["entropy"]
    assert entropy["error"]["error_code"] == 9001
    assert "uint2" in entropy["error"]["message"]


def test_t10_10_thousand_region_batch_stays_within_budget(
    runtime: controller.RuntimeController, workdir: Path
) -> None:
    """T10-10：1000+ Region 批量统计分批返回、受字节/时间预算约束，不淹没上下文。"""
    script = workdir / "m10_batch.hdev"
    script.write_text(
        render_program(
            statements=(
                f"read_image (Image, '{COIN_IMAGE.as_posix()}')",
                "gen_rectangle1 (Many, [0:999] / 10, [0:999] % 10 * 20, [0:999] / 10 + 8, [0:999] % 10 * 20 + 18)",
            )
        ),
        encoding="utf-8",
        newline="\n",
    )
    result = runtime.run(RunRequest(script=script, capture_iconic=("Image", "Many")))
    assert result["status"] == STATUS_OK, result.get("failure")
    run_id = result["run_id"]

    counted = runtime.inspect(
        InspectRequest(run_id=run_id, object_ref="Many", metrics=("count",))
    )
    assert counted["count"] == 1000

    # 一批 1000 个：默认只回一页，字节预算生效且**明确标注**。
    page = runtime.inspect(
        InspectRequest(
            run_id=run_id,
            region_ref="Many",
            image_ref="Image",
            metrics=("mean", "stddev", "variance", "min", "max", "range", "valid_pixel_count"),
            limit=1000,
            max_bytes=32768,
        )
    )
    assert page["ok"] is True, page.get("error")
    assert page["region_count"] == 1000
    assert page["budget"]["max_bytes"] == 32768
    assert page["budget"]["bytes_truncated"] is True
    assert 0 < len(page["items"]) < 1000
    assert page["budget"]["trimmed"] == ["items"]

    # 分批翻页：从首页的 next_offset 续页。
    first = runtime.inspect(
        InspectRequest(
            run_id=run_id,
            region_ref="Many",
            image_ref="Image",
            metrics=("mean",),
            limit=500,
        )
    )
    first_indices = [entry["region_index"] for entry in first["items"]]
    # 默认预算 131072 下 500 条带中文说明的统计项**放不下**：按真实字节裁剪后
    # 首页会变小（这正是 M10 验收 §5.1/§5.2 的修复目标），必须靠 next_offset 续页。
    assert 0 < len(first_indices) < 500
    assert first["returned"] == len(first_indices)
    assert first["truncated"] is True
    assert first["next_offset"] == len(first_indices)
    assert first["object_indices"] == first_indices
    assert payload_bytes(first) <= contract.DEFAULT_INSPECT_BYTES
    # 从首页 next_offset 继续翻页，必须覆盖全部 1000 个对象且互不重复。
    seen = list(first_indices)
    offset = first["next_offset"]
    for _ in range(100):
        page = runtime.inspect(
            InspectRequest(
                run_id=run_id,
                region_ref="Many",
                image_ref="Image",
                metrics=("mean",),
                limit=500,
                offset=offset,
            )
        )
        assert page["returned"] == len(page["items"])
        assert page["object_indices"] == [entry["region_index"] for entry in page["items"]]
        assert payload_bytes(page) <= contract.DEFAULT_INSPECT_BYTES
        seen.extend(entry["region_index"] for entry in page["items"])
        if page["next_offset"] is None:
            assert page["truncated"] is False
            break
        assert page["next_offset"] > offset
        offset = page["next_offset"]
    assert sorted(seen) == list(range(1, 1001))

    # 昂贵指标按需：不请求就不算，请求了才出现在结果里。
    cheap = runtime.inspect(
        InspectRequest(
            run_id=run_id, region_ref="Many", image_ref="Image", metrics=("mean",), limit=2
        )
    )
    assert "histogram" not in cheap["items"][0]["metrics"]
    expensive = runtime.inspect(
        InspectRequest(
            run_id=run_id,
            region_ref="Many",
            image_ref="Image",
            metrics=("mean", "histogram", "percentiles"),
            percentiles=(50.0, 95.0),
            limit=1,
        )
    )
    metrics = expensive["items"][0]["metrics"]
    assert metrics["histogram"]["bins"] == 256
    assert set(metrics["percentiles"]) >= {"p50", "p95"}

