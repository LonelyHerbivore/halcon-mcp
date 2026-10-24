"""M11：Agent Viewport 的真实 HALCON 测试（T11-V1..T11-V7）。

运行方式（与 ``tests/test_runtime_halcon.py`` 相同，借用独立 Runtime 环境的
site-packages，不改产品依赖）::

    PYTHONPATH=".venv-runtime/Lib/site-packages" \\
        .venv/Scripts/python.exe -m pytest tests/test_runtime_viewport_halcon.py -q

为什么单独成文件：Viewport 的验收口径是「像素与坐标保真」，与 M9/M10 的执行语义
无关；独立文件可以让 M11 的证据（PASS/FAIL）单独跑、单独引用。

T11-V8（真实 Agent 通过 MCP 完成 open→focus→zoom→pan→查像素）需要 MCP 客户端
驱动，由 ``scripts/e2e_m11_viewport.py`` 覆盖。
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from halcon_mcp.runtime import contract, controller
from halcon_mcp.runtime.contract import (
    STATUS_OK,
    InspectRequest,
    RunRequest,
)
from halcon_mcp.writers.hdevelop import render_program

pytest.importorskip("halcon")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
COIN_IMAGE = PROJECT_ROOT / "halcon test" / "test img.png"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture(scope="module")
def runtime(tmp_path_factory: pytest.TempPathFactory) -> controller.RuntimeController:
    base = tmp_path_factory.mktemp("m11-halcon")
    config = controller.RuntimeWorkerConfig(home=base / "home", work_dir=base / "work")
    ctl = controller.RuntimeController(config)
    yield ctl
    ctl.close()


# ---------------------------------------------------------------------------
# 素材：可由公式独立复算的确定性图像
# ---------------------------------------------------------------------------


def _make_byte_ramp(ha: object, path: Path, width: int = 4000, height: int = 3000) -> None:
    """4000x3000 byte 灰阶斜坡：像素值 = 0.07*row + 0.05*col + 20（截断到 0..255）。"""
    image = ha.gen_image_gray_ramp(0.07, 0.05, 20.0, 0, 0, width, height)  # type: ignore[attr-defined]
    ha.write_image(image, "png", 0, str(path))  # type: ignore[attr-defined]


def _make_rgb(ha: object, path: Path, width: int = 240, height: int = 180) -> None:
    gray = ha.gen_image_gray_ramp(0.5, 0.3, 40.0, 0, 0, width, height)  # type: ignore[attr-defined]
    ha.write_image(ha.compose3(gray, gray, gray), "png", 0, str(path))  # type: ignore[attr-defined]


def _make_uint2(ha: object, path: Path, width: int = 320, height: int = 240) -> None:
    image = ha.gen_image_const("uint2", width, height)  # type: ignore[attr-defined]
    rect = ha.gen_rectangle1(0, 0, height - 1, width - 1)  # type: ignore[attr-defined]
    image = ha.paint_region(rect, image, 40000, "fill")  # type: ignore[attr-defined]
    ha.set_grayval(image, [0, 1, 2, 3], [0, 1, 2, 3], [0, 1234, 32768, 65535])  # type: ignore[attr-defined]
    ha.write_image(image, "png", 0, str(path))  # type: ignore[attr-defined]


def _make_real(ha: object, path: Path, width: int = 160, height: int = 120) -> None:
    """real 图像无法写 PNG（本机实测 #9001），用 TIFF 保存原始浮点值。"""
    gray = ha.gen_image_gray_ramp(0.0, 0.25, 10.0, 0, 0, width, height)  # type: ignore[attr-defined]
    real = ha.convert_image_type(gray, "real")  # type: ignore[attr-defined]
    ha.set_grayval(real, [0, 1, 2, 3], [0, 1, 2, 3], [-2.5, 0.0, 3.25, 250.0])  # type: ignore[attr-defined]
    ha.write_image(real, "tiff", 0, str(path))  # type: ignore[attr-defined]


def _view_fixture_run(runtime: controller.RuntimeController, workdir: Path) -> dict:
    """执行一次硬币脚本，留下 Image / SelectedRegions / CoinsXld 的引用。"""
    script = workdir / "m11_regions.hdev"
    script.write_text(
        render_program(
            statements=(
                f"read_image (Image, '{COIN_IMAGE.as_posix()}')",
                # 与 halcon test/detect_coins.hdev 同一套分割参数（DynOffset=5 → 16 枚），
                # 这样 SelectRegions 是 16 个独立硬币，而不是覆盖全图的单一区域。
                "mean_image (Image, MeanImage, 51, 51)",
                "dyn_threshold (Image, MeanImage, RegionDyn, 5, 'dark')",
                "closing_circle (RegionDyn, RegionClosed, 2.0)",
                "fill_up (RegionClosed, RegionFilled)",
                "opening_circle (RegionFilled, RegionOpened, 1.0)",
                "connection (RegionOpened, ConnectedRegions)",
                "select_shape (ConnectedRegions, SelectedRegions, ['area','circularity'], "
                "'and', [900, 0.70], [1800, 1.0])",
                "gen_contour_region_xld (SelectedRegions, CoinsXld, 'border')",
            )
        ),
        encoding="utf-8",
        newline="\n",
    )
    result = runtime.run(
        RunRequest(
            script=script,
            capture_iconic=("Image", "SelectedRegions", "CoinsXld"),
        )
    )
    assert result["status"] == STATUS_OK, result.get("failure")
    return result


# ---------------------------------------------------------------------------
# T11-V1
# ---------------------------------------------------------------------------


def test_t11_v1_native_roi_matches_source_pixels_and_file_hash(
    runtime: controller.RuntimeController, workdir: Path
) -> None:
    """T11-V1：4000x3000 上的 native_roi 尺寸/逐像素/原图坐标一致，源文件哈希不变。"""
    import halcon as ha  # noqa: PLC0415 - 只在带绑定的环境执行

    image_path = workdir / "m11_big.png"
    _make_byte_ramp(ha, image_path)
    sha_before = _sha(image_path)
    opened = runtime.view(
        "open",
        {"image_path": str(image_path), "viewport_width": 800, "viewport_height": 600},
        image_path=image_path,
    )
    assert opened["ok"] is True, opened.get("error")
    assert (opened["source"]["width"], opened["source"]["height"]) == (4000, 3000)
    captured = runtime.view("capture", {"view_id": opened["view_id"], "mode": "both"})
    assert captured["ok"] is True, captured.get("error")
    roi = captured["native_roi"]
    assert (roi["width"], roi["height"]) == (800, 600)
    assert roi["lossless"] is True
    assert roi["roundtrip"]["pixels_equal"] is True
    assert roi["roundtrip"]["dtype_match"] is True

    decoded = ha.read_image(str(roi["path"]))
    expected = ha.crop_rectangle1(
        ha.read_image(str(image_path)),
        roi["row1"],
        roi["column1"],
        roi["row2"],
        roi["column2"],
    )
    grid = [
        (row, column)
        for row in range(0, roi["height"], 37)
        for column in range(0, roi["width"], 41)
    ]
    rows = [pair[0] for pair in grid]
    columns = [pair[1] for pair in grid]
    assert list(ha.get_grayval(decoded, rows, columns)) == list(
        ha.get_grayval(expected, rows, columns)
    )
    assert captured["source_file_unchanged"] is True
    assert _sha(image_path) == sha_before
    assert captured["display"]["fidelity"] == "exact_native_1to1"


# ---------------------------------------------------------------------------
# T11-V2
# ---------------------------------------------------------------------------


def test_t11_v2_zoom_pan_have_no_cumulative_drift(
    runtime: controller.RuntimeController, workdir: Path
) -> None:
    """T11-V2：连续 zoom ×2/×4/×8 与 pan，中心与正反映射无累计偏移。"""
    import halcon as ha  # noqa: PLC0415

    image_path = workdir / "m11_drift.png"
    _make_byte_ramp(ha, image_path)
    opened = runtime.view(
        "open",
        {
            "image_path": str(image_path),
            "viewport_width": 400,
            "viewport_height": 300,
            "center_row": 1500.0,
            "center_column": 2000.0,
        },
        image_path=image_path,
    )
    view_id = opened["view_id"]
    centers: list[dict[str, float]] = []
    zooms: list[float] = []
    for _ in range(3):
        updated = runtime.view("update", {"view_id": view_id, "zoom_factor": 2.0})
        assert updated["ok"] is True, updated.get("error")
        centers.append(updated["view"]["center"])
        zooms.append(updated["view"]["zoom"])
    assert zooms == pytest.approx([2.0, 4.0, 8.0])
    assert all(center == centers[0] for center in centers)
    assert centers[0]["row"] == pytest.approx(1500.0)
    assert centers[0]["column"] == pytest.approx(2000.0)

    captured = runtime.view("capture", {"view_id": view_id, "mode": "both"})
    assert captured["ok"] is True
    geometry = captured["geometry"]
    roi = geometry["native_roi"]
    visible = geometry["visible_roi"]
    assert (roi["width"], roi["height"]) == (50, 38)
    assert visible["row1"] <= 1500.0 <= visible["row2"]
    assert visible["column1"] <= 2000.0 <= visible["column2"]
    assert geometry["display"]["fidelity"] == "nearest_integer_upscale"

    panned = runtime.view("update", {"view_id": view_id, "pan_row": 40.0, "pan_column": -80.0})
    assert panned["ok"] is True
    assert panned["view"]["center"]["row"] == pytest.approx(1500.0 + 40.0 / 8.0)
    assert panned["view"]["center"]["column"] == pytest.approx(2000.0 - 80.0 / 8.0)
    again = runtime.view("update", {"view_id": view_id, "pan_row": 40.0, "pan_column": -80.0})
    assert again["view"]["center"]["row"] == pytest.approx(1500.0 + 2 * 40.0 / 8.0)
    assert again["view"]["center"]["column"] == pytest.approx(2000.0 - 2 * 80.0 / 8.0)


# ---------------------------------------------------------------------------
# T11-V3
# ---------------------------------------------------------------------------


def test_t11_v3_display_pixels_map_to_source_samples(
    runtime: controller.RuntimeController, workdir: Path
) -> None:
    """T11-V3：nearest 放大的每个显示像素都对应正确原始采样值；缩小标注为重采样。"""
    import halcon as ha  # noqa: PLC0415

    image_path = workdir / "m11_nearest.png"
    _make_byte_ramp(ha, image_path, width=1200, height=900)
    opened = runtime.view(
        "open",
        {"image_path": str(image_path), "viewport_width": 240, "viewport_height": 160},
        image_path=image_path,
    )
    view_id = opened["view_id"]
    for zoom in (1.0, 2.0, 4.0, 8.0):
        runtime.view("update", {"view_id": view_id, "zoom": zoom})
        captured = runtime.view("capture", {"view_id": view_id, "mode": "both"})
        assert captured["ok"] is True, captured.get("error")
        display, roi = captured["display"], captured["native_roi"]
        # viewport 240x160 能被 1/2/4/8 整除，所以显示网格恒为 240x160
        assert (display["width"], display["height"]) == (240, 160)
        display_image = ha.read_image(str(display["path"]))
        roi_image = ha.read_image(str(roi["path"]))
        grid = [
            (row, column)
            for row in range(0, display["height"], 11)
            for column in range(0, display["width"], 13)
        ]
        values = list(
            ha.get_grayval(
                display_image, [pair[0] for pair in grid], [pair[1] for pair in grid]
            )
        )
        expected: list[object] = []
        for display_row, display_column in grid:
            source_row = roi["row1"] + display_row * roi["height"] // display["height"]
            source_column = roi["column1"] + display_column * roi["width"] // display["width"]
            expected.append(
                ha.get_grayval(
                    roi_image,
                    [source_row - roi["row1"]],
                    [source_column - roi["column1"]],
                )[0]
            )
        assert values == expected, f"zoom={zoom} 的显示像素与原始采样值不一致"
        if zoom > 1.0:
            assert display["fidelity"] == "nearest_integer_upscale"
            assert display["lossless_vs_source"] is False

    runtime.view("update", {"view_id": view_id, "zoom": 0.5})
    downscaled = runtime.view("capture", {"view_id": view_id, "mode": "display"})
    assert downscaled["display"]["fidelity"] == "nearest_resampled_downscale"
    assert downscaled["display"]["resampled"] is True
    assert downscaled["display"]["lossless_vs_source"] is False
    assert downscaled["display"]["width"] == 240


# ---------------------------------------------------------------------------
# T11-V4
# ---------------------------------------------------------------------------


def test_t11_v4_layers_are_display_only_and_geometry_is_untouched(
    runtime: controller.RuntimeController, workdir: Path
) -> None:
    """T11-V4：Region/XLD 叠加可见且定位正确，隐藏后无残留，原始几何不变。"""
    import halcon as ha  # noqa: PLC0415

    run = _view_fixture_run(runtime, workdir)
    run_id = run["run_id"]
    region_ref = f"{run_id}:SelectedRegions"
    xld_ref = f"{run_id}:CoinsXld"
    areas_before = runtime.inspect(
        InspectRequest(
            run_id=run_id, object_ref="SelectedRegions", metrics=("area",), limit=64
        )
    )
    lengths_before = runtime.inspect(
        InspectRequest(
            run_id=run_id, object_ref="CoinsXld", metrics=("length",), limit=64
        )
    )
    assert areas_before["ok"] is True and lengths_before["ok"] is True

    opened = runtime.view(
        "open",
        {
            "image_ref": f"{run_id}:Image",
            "run_id": run_id,
            "viewport_width": 300,
            "viewport_height": 300,
        },
    )
    assert opened["ok"] is True, opened.get("error")
    view_id = opened["view_id"]
    runtime.view(
        "update",
        {
            "view_id": view_id,
            "focus_object_ref": region_ref,
            "focus_index": 1,
            "focus_padding": 1.0,
            "focus_run_id": run_id,
        },
    )
    plain = runtime.view("capture", {"view_id": view_id, "mode": "display"})
    assert plain["ok"] is True
    assert plain["display"]["layers_included"] is False
    with_layers = runtime.view(
        "capture",
        {
            "view_id": view_id,
            "mode": "display",
            "layers": {
                "regions": {
                    "enabled": True,
                    "region_ref": region_ref,
                    "mode": "outline",
                    "color": [0, 255, 0],
                    "line_width": 2,
                },
                "xld": {"enabled": True, "xld_ref": xld_ref, "color": [255, 0, 0]},
                "indices": {"enabled": True, "region_ref": region_ref, "font_size": 12},
            },
        },
    )
    assert with_layers["ok"] is True, with_layers.get("error")
    applied = {entry["layer"]: entry for entry in with_layers["display"]["layers"]}
    assert applied["regions"]["objects"] >= 1
    assert applied["xld"]["objects"] >= 1
    assert applied["indices"]["labels"] >= 1

    plain_image = ha.read_image(str(plain["display"]["path"]))
    layered_image = ha.read_image(str(with_layers["display"]["path"]))
    width = plain["display"]["width"]
    height = plain["display"]["height"]
    grid = [
        (row, column) for row in range(0, height, 7) for column in range(0, width, 7)
    ]
    rows = [pair[0] for pair in grid]
    columns = [pair[1] for pair in grid]
    plain_values = list(ha.get_grayval(plain_image, rows, columns))
    layered_values = list(ha.get_grayval(layered_image, rows, columns))
    changed = sum(
        1 for left, right in zip(plain_values, layered_values, strict=True) if left != right
    )
    assert changed > 0, "叠加图层没有改变任何采样像素，说明图层未真正绘制"

    hidden = runtime.view(
        "capture",
        {
            "view_id": view_id,
            "mode": "display",
            "layers": {
                "regions": {"enabled": False},
                "xld": {"enabled": False},
                "indices": {"enabled": False},
            },
        },
    )
    assert hidden["ok"] is True
    assert hidden["display"]["layers_included"] is False
    hidden_values = list(
        ha.get_grayval(ha.read_image(str(hidden["display"]["path"])), rows, columns)
    )
    assert hidden_values == plain_values, "隐藏图层后仍残留画线"

    areas_after = runtime.inspect(
        InspectRequest(
            run_id=run_id, object_ref="SelectedRegions", metrics=("area",), limit=64
        )
    )
    lengths_after = runtime.inspect(
        InspectRequest(
            run_id=run_id, object_ref="CoinsXld", metrics=("length",), limit=64
        )
    )
    assert areas_after["objects"] == areas_before["objects"]
    assert lengths_after["objects"] == lengths_before["objects"]
    assert with_layers["source_objects_unchanged"] is True


# ---------------------------------------------------------------------------
# T11-V5
# ---------------------------------------------------------------------------


def test_t11_v5_focus_targets_one_object_and_reports_bad_inputs(
    runtime: controller.RuntimeController, workdir: Path
) -> None:
    """T11-V5：focus 正确定位指定硬币；超范围/空对象/非整数中心/边界 ROI 有明确处理。"""
    run = _view_fixture_run(runtime, workdir)
    run_id = run["run_id"]
    region_ref = f"{run_id}:SelectedRegions"
    opened = runtime.view(
        "open",
        {
            "image_ref": f"{run_id}:Image",
            "run_id": run_id,
            "viewport_width": 300,
            "viewport_height": 300,
        },
    )
    view_id = opened["view_id"]
    centers = runtime.inspect(
        InspectRequest(
            run_id=run_id,
            object_ref="SelectedRegions",
            metrics=("center", "bbox"),
            limit=64,
        )
    )
    target = centers["objects"][2]  # 1 起索引 3
    focused = runtime.view(
        "update",
        {
            "view_id": view_id,
            "focus_object_ref": region_ref,
            "focus_index": 3,
            "focus_padding": 0.25,
            "focus_run_id": run_id,
        },
    )
    assert focused["ok"] is True, focused.get("error")
    assert focused["focus"]["index"] == 3
    # focus 以 **bbox 中心**为视野中心（这样 bbox 才对称铺满），不是质心；
    # 两者相差必须远小于一个硬币尺寸（这里 <= 1 px）。
    box = target["bbox"]
    assert focused["focus"]["bbox"] == pytest.approx(box)
    assert focused["view"]["center"]["row"] == pytest.approx((box[0] + box[2]) / 2.0)
    assert focused["view"]["center"]["column"] == pytest.approx((box[1] + box[3]) / 2.0)
    assert abs(focused["view"]["center"]["row"] - target["center"][0]) <= 1.0
    assert abs(focused["view"]["center"]["column"] - target["center"][1]) <= 1.0
    visible = focused["geometry"]["visible_roi"]
    bbox = focused["focus"]["bbox"]
    assert visible["row1"] <= bbox[0] and bbox[2] <= visible["row2"]
    assert visible["column1"] <= bbox[1] and bbox[3] <= visible["column2"]

    out_of_range = runtime.view(
        "update",
        {
            "view_id": view_id,
            "focus_object_ref": region_ref,
            "focus_index": 9999,
            "focus_run_id": run_id,
        },
    )
    assert out_of_range["ok"] is False
    assert out_of_range["error"]["kind"] == contract.KIND_OBJECT_INDEX_OUT_OF_RANGE

    missing = runtime.view(
        "update",
        {"view_id": view_id, "focus_object_ref": "NotThere", "focus_run_id": run_id},
    )
    assert missing["ok"] is False
    assert missing["error"]["kind"] == contract.KIND_OBJECT_NOT_FOUND

    fractional = runtime.view(
        "update", {"view_id": view_id, "center_row": 100.75, "center_column": 200.25}
    )
    assert fractional["ok"] is True
    assert fractional["view"]["center"] == {"row": 100.75, "column": 200.25}

    corner = runtime.view(
        "update", {"view_id": view_id, "center_row": 0.0, "center_column": 0.0, "zoom": 1.0}
    )
    assert corner["ok"] is True
    edge = runtime.view("capture", {"view_id": view_id, "mode": "both"})
    native = edge["geometry"]["native_roi"]
    assert native["row1"] == 0 and native["column1"] == 0
    assert native["clipped_to_image"] is True
    assert edge["native_roi"]["width"] <= 300 and edge["native_roi"]["height"] <= 300


# ---------------------------------------------------------------------------
# T11-V6
# ---------------------------------------------------------------------------


def test_t11_v6_png_bit_depth_roundtrip_and_mapping(
    runtime: controller.RuntimeController, workdir: Path
) -> None:
    """T11-V6：按解码后的像素与类型判定无损；real 返回声明映射的显示图。"""
    import halcon as ha  # noqa: PLC0415

    gray_path = workdir / "m11_gray8.png"
    _make_byte_ramp(ha, gray_path, width=400, height=300)
    gray_view = runtime.view(
        "open",
        {"image_path": str(gray_path), "viewport_width": 400, "viewport_height": 300},
        image_path=gray_path,
    )
    gray_capture = runtime.view("capture", {"view_id": gray_view["view_id"], "mode": "both"})
    assert gray_capture["native_roi"]["lossless"] is True
    assert gray_capture["native_roi"]["roundtrip"]["source_dtype"] == "byte"
    assert gray_capture["native_roi"]["roundtrip"]["pixels_equal"] is True

    rgb_path = workdir / "m11_rgb8.png"
    _make_rgb(ha, rgb_path)
    rgb_view = runtime.view(
        "open",
        {"image_path": str(rgb_path), "viewport_width": 240, "viewport_height": 180},
        image_path=rgb_path,
    )
    rgb_capture = runtime.view("capture", {"view_id": rgb_view["view_id"], "mode": "both"})
    assert rgb_capture["native_roi"]["preview_channels"] == 3
    assert rgb_capture["native_roi"]["lossless"] is True
    assert rgb_capture["native_roi"]["roundtrip"]["channels_match"] is True
    assert rgb_capture["native_roi"]["roundtrip"]["pixels_equal"] is True

    u2_path = workdir / "m11_gray16.png"
    _make_uint2(ha, u2_path)
    u2_view = runtime.view(
        "open",
        {"image_path": str(u2_path), "viewport_width": 320, "viewport_height": 240},
        image_path=u2_path,
    )
    u2_capture = runtime.view("capture", {"view_id": u2_view["view_id"], "mode": "both"})
    roi = u2_capture["native_roi"]
    assert roi["lossless"] is True
    assert roi["roundtrip"]["source_dtype"] == "uint2"
    assert roi["roundtrip"]["decoded_dtype"] == "uint2"
    assert roi["roundtrip"]["pixels_equal"] is True
    decoded = ha.read_image(str(roi["path"]))
    assert str(ha.get_image_type(decoded)[0]) == "uint2"
    assert list(ha.get_grayval(decoded, [0, 1, 2, 3], [0, 1, 2, 3])) == [0, 1234, 32768, 65535]

    real_path = workdir / "m11_real.tiff"
    _make_real(ha, real_path)
    real_view = runtime.view(
        "open",
        {"image_path": str(real_path), "viewport_width": 160, "viewport_height": 120},
        image_path=real_path,
    )
    real_capture = runtime.view("capture", {"view_id": real_view["view_id"], "mode": "both"})
    real_roi = real_capture["native_roi"]
    assert real_roi["lossless"] is False
    assert real_roi["fidelity"] == "native_roi_linear_mapped"
    mapping = real_roi["display_mapping"]
    assert mapping["kind"] == "linear_minmax_to_byte"
    assert mapping["source_dtype"] == "real"
    assert mapping["lossless"] is False
    assert mapping["source_max"] > mapping["source_min"]
    assert str(ha.get_image_type(ha.read_image(str(real_roi["path"])))[0]) == "byte"
    assert real_capture["display"]["display_mapping"]["source_dtype"] == "real"


# ---------------------------------------------------------------------------
# T11-V7
# ---------------------------------------------------------------------------


def test_t11_v7_two_runs_share_viewport_and_roi_does_not_touch_data(
    runtime: controller.RuntimeController, workdir: Path
) -> None:
    """T11-V7：两次相同 run 的视口坐标/倍率完全一致；ROI 裁剪不改算法数据。"""
    import halcon as ha  # noqa: PLC0415

    first = _view_fixture_run(runtime, workdir)
    second = _view_fixture_run(runtime, workdir)
    assert first["run_id"] != second["run_id"]
    snapshots: list[dict] = []
    for run in (first, second):
        run_id = run["run_id"]
        ref = f"{run_id}:SelectedRegions"
        opened = runtime.view(
            "open",
            {
                "image_ref": f"{run_id}:Image",
                "run_id": run_id,
                "viewport_width": 250,
                "viewport_height": 250,
            },
        )
        view_id = opened["view_id"]
        runtime.view(
            "update",
            {
                "view_id": view_id,
                "focus_object_ref": ref,
                "focus_index": 2,
                "focus_padding": 0.5,
                "focus_run_id": run_id,
            },
        )
        runtime.view("update", {"view_id": view_id, "zoom_factor": 2.0})
        captured = runtime.view("capture", {"view_id": view_id, "mode": "both"})
        assert captured["ok"] is True, captured.get("error")
        snapshots.append(captured)

    assert snapshots[0]["view"]["center"] == snapshots[1]["view"]["center"]
    assert snapshots[0]["view"]["zoom"] == snapshots[1]["view"]["zoom"]
    assert snapshots[0]["geometry"]["native_roi"] == snapshots[1]["geometry"]["native_roi"]
    assert snapshots[0]["display"]["fidelity"] == snapshots[1]["display"]["fidelity"]

    left = ha.read_image(str(snapshots[0]["display"]["path"]))
    right = ha.read_image(str(snapshots[1]["display"]["path"]))
    grid = [
        (row, column)
        for row in range(0, snapshots[0]["display"]["height"], 17)
        for column in range(0, snapshots[0]["display"]["width"], 19)
    ]
    rows = [pair[0] for pair in grid]
    columns = [pair[1] for pair in grid]
    assert list(ha.get_grayval(left, rows, columns)) == list(
        ha.get_grayval(right, rows, columns)
    )

    for run in (first, second):
        run_id = run["run_id"]
        first_read = runtime.inspect(
            InspectRequest(
                run_id=run_id, object_ref="SelectedRegions", metrics=("area",), limit=64
            )
        )
        second_read = runtime.inspect(
            InspectRequest(
                run_id=run_id, object_ref="SelectedRegions", metrics=("area",), limit=64
            )
        )
        assert first_read["objects"] == second_read["objects"]
        xld = runtime.inspect(
            InspectRequest(
                run_id=run_id,
                object_ref="CoinsXld",
                metrics=("length", "bbox"),
                limit=64,
            )
        )
        assert xld["ok"] is True
        assert all(entry["length"] > 0 for entry in xld["objects"])
