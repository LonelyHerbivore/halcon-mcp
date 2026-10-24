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


def _make_channels(
    ha: object, path: Path, channels: int, width: int = 96, height: int = 72
) -> None:
    """2/4 通道 byte 图：PNG 写不出来（实测 #9005），只能用 TIFF 作为素材。"""
    gray = ha.gen_image_gray_ramp(0.8, 0.6, 30.0, 0, 0, width, height)  # type: ignore[attr-defined]
    image = (
        ha.compose2(gray, gray)  # type: ignore[attr-defined]
        if channels == 2
        else ha.compose4(gray, gray, gray, gray)  # type: ignore[attr-defined]
    )
    ha.write_image(image, "tiff", 0, str(path))  # type: ignore[attr-defined]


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
            ha.get_grayval(display_image, [pair[0] for pair in grid], [pair[1] for pair in grid])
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
        InspectRequest(run_id=run_id, object_ref="SelectedRegions", metrics=("area",), limit=64)
    )
    lengths_before = runtime.inspect(
        InspectRequest(run_id=run_id, object_ref="CoinsXld", metrics=("length",), limit=64)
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
    grid = [(row, column) for row in range(0, height, 7) for column in range(0, width, 7)]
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
        InspectRequest(run_id=run_id, object_ref="SelectedRegions", metrics=("area",), limit=64)
    )
    lengths_after = runtime.inspect(
        InspectRequest(run_id=run_id, object_ref="CoinsXld", metrics=("length",), limit=64)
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
    assert list(ha.get_grayval(left, rows, columns)) == list(ha.get_grayval(right, rows, columns))

    for run in (first, second):
        run_id = run["run_id"]
        first_read = runtime.inspect(
            InspectRequest(run_id=run_id, object_ref="SelectedRegions", metrics=("area",), limit=64)
        )
        second_read = runtime.inspect(
            InspectRequest(run_id=run_id, object_ref="SelectedRegions", metrics=("area",), limit=64)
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


# ---------------------------------------------------------------------------
# M11 修复回合：独立验收 §5.1 / §5.2 / §5.3 / §5.4 的回归
# ---------------------------------------------------------------------------


def test_fix1_two_and_four_channel_capture_is_not_9005(
    runtime: controller.RuntimeController, workdir: Path
) -> None:
    """§5.1：2/4 通道此前在 capture 时抛 #9005，整条请求失败。

    修复后：捕获成功，降通道有显式声明，被保留的通道像素仍与源一致。
    """
    import halcon as ha  # noqa: PLC0415

    for channels, used in ((2, [1]), (4, [1, 2, 3])):
        path = workdir / f"m11_ch{channels}.tiff"
        _make_channels(ha, path, channels)
        source = ha.read_image(str(path))
        assert int(ha.count_channels(source)[0]) == channels

        opened = runtime.view(
            "open",
            {"image_path": str(path), "viewport_width": 96, "viewport_height": 72},
            image_path=path,
        )
        assert opened["ok"] is True, opened.get("error")
        assert opened["source"]["channels"] == channels

        for mode in ("display", "native_roi", "both"):
            captured = runtime.view("capture", {"view_id": opened["view_id"], "mode": mode})
            assert captured["ok"] is True, (channels, mode, captured.get("error"))
            assert captured.get("error") is None

        captured = runtime.view("capture", {"view_id": opened["view_id"], "mode": "both"})
        roi = captured["native_roi"]
        assert roi["lossless"] is False, "降通道不是无损，不能声称 lossless"
        assert roi["fidelity"] == "native_roi_linear_mapped"
        mapping = roi["display_mapping"]
        assert mapping["kind"] == "channel_reduced_to_png"
        assert mapping["source_channels"] == channels
        assert mapping["used_channels"] == used
        assert mapping["channel_truncated"] is True
        # 降通道后的图必须是 PNG 可写的 1/3 通道。
        decoded = ha.read_image(str(roi["path"]))
        assert int(ha.count_channels(decoded)[0]) in (1, 3)

        display = captured["display"]
        assert display["preview_channels"] in (1, 3)
        assert display["display_mapping"]["kind"] == "channel_reduced_to_png"
        assert display["lossless_vs_source"] is False

        # 保留通道的像素确实来自源图（不是全黑/全白占位）。
        first = ha.access_channel(source, used[0])
        kept = ha.read_image(str(roi["path"]))
        kept_channel = kept if int(ha.count_channels(kept)[0]) == 1 else ha.access_channel(kept, 1)
        grid = [(row, column) for row in range(0, 72, 11) for column in range(0, 96, 13)]
        rows = [pair[0] for pair in grid]
        columns = [pair[1] for pair in grid]
        assert list(ha.get_grayval(kept_channel, rows, columns)) == list(
            ha.get_grayval(first, rows, columns)
        )


def test_fix2_error_kinds_are_passed_through(
    runtime: controller.RuntimeController, workdir: Path
) -> None:
    """§5.2：契约错误必须保留 kind，而不是退化成 unknown。

    ``layer_required`` 此前不报错（只回 skipped），现在必须显式失败。
    """
    import halcon as ha  # noqa: PLC0415

    path = workdir / "m11_err.png"
    _make_byte_ramp(ha, path, width=64, height=48)
    opened = runtime.view(
        "open",
        {"image_path": str(path), "viewport_width": 64, "viewport_height": 48},
        image_path=path,
    )
    view_id = opened["view_id"]

    out_of_range = runtime.view(
        "capture", {"view_id": view_id, "mode": "native_roi", "roi": [0, 0, 999, 63]}
    )
    assert out_of_range["ok"] is False
    assert out_of_range["error"]["kind"] == "roi_out_of_range", out_of_range["error"]

    reversed_roi = runtime.view(
        "capture", {"view_id": view_id, "mode": "native_roi", "roi": [10, 10, 0, 0]}
    )
    assert reversed_roi["ok"] is False
    assert reversed_roi["error"]["kind"] == "roi_out_of_range"

    unknown_layer = runtime.view(
        "capture",
        {"view_id": view_id, "mode": "display", "layers": {"bogus": {"enabled": True}}},
    )
    assert unknown_layer["ok"] is False
    assert unknown_layer["error"]["kind"] == "invalid_request", unknown_layer["error"]

    missing_ref = runtime.view(
        "capture",
        {"view_id": view_id, "mode": "display", "layers": {"regions": {"enabled": True}}},
    )
    assert missing_ref["ok"] is False
    assert missing_ref["error"]["kind"] == "layer_required", missing_ref["error"]
    assert "region_ref" in missing_ref["error"]["message"]


def test_p1_rejected_layers_do_not_poison_the_view(
    runtime: controller.RuntimeController, workdir: Path
) -> None:
    """复验 r2 §5.1：缺 *_ref 被拒后，视图不能被永久污染。

    失败请求必须是**无副作用**的：紧随其后的普通 capture 仍要成功，且层配置
    仍是失败前的有效值；反过来，成功请求的图层更新必须持久生效。
    """
    run = _view_fixture_run(runtime, workdir)
    run_id = run["run_id"]
    region_ref = f"{run_id}:SelectedRegions"
    xld_ref = f"{run_id}:CoinsXld"

    view = runtime.view(
        "open",
        {
            "image_ref": f"{run_id}:Image",
            "run_id": run_id,
            "viewport_width": 300,
            "viewport_height": 300,
        },
    )
    view_id = view["view_id"]

    # 1) 三个图层各发一次缺 ref 的请求，都必须被拒且注明缺哪个字段。
    for layer, field in (("regions", "region_ref"), ("xld", "xld_ref"), ("indices", "region_ref")):
        for mode in ("display", "both"):
            rejected = runtime.view(
                "capture",
                {"view_id": view_id, "mode": mode, "layers": {layer: {"enabled": True}}},
            )
            assert rejected["ok"] is False, (layer, mode)
            assert rejected["error"]["kind"] == "layer_required"
            assert field in rejected["error"]["message"]

        # 2) 紧接着的普通 capture 必须仍然成功（这就是「视图没变砖」）。
        #    这一条是复验 §5.1 的直接症状；放在状态断言之前，失败时先看到污染本身。
        after = runtime.view("capture", {"view_id": view_id, "mode": "display"})
        assert after["ok"] is True, (
            f"{layer} 缺 ref 被拒后普通 capture 仍应成功：{after.get('error')}"
        )
        assert after["display"]["layers_included"] is False
        assert after["view"]["layers"][layer]["enabled"] is False, (
            "被拒的 layers 不得写入视图状态"
        )

    # 3) update_view 的 layers 同样先验证后提交。
    bad_update = runtime.view(
        "update", {"view_id": view_id, "layers": {"xld": {"enabled": True}}}
    )
    assert bad_update["ok"] is False
    assert bad_update["error"]["kind"] == "layer_required"
    assert runtime.view("capture", {"view_id": view_id, "mode": "display"})["ok"] is True

    # 4) 合法图层更新必须持久：下一次不带 layers 的 capture 仍带着它。
    good = runtime.view(
        "capture",
        {
            "view_id": view_id,
            "mode": "display",
            "layers": {"regions": {"enabled": True, "region_ref": region_ref}},
        },
    )
    assert good["ok"] is True, good.get("error")
    assert good["display"]["layers_included"] is True
    persisted = runtime.view("capture", {"view_id": view_id, "mode": "display"})
    assert persisted["ok"] is True
    assert persisted["display"]["layers_included"] is True
    applied = {entry["layer"]: entry for entry in persisted["display"]["layers"]}
    assert applied["regions"]["ref"] == "SelectedRegions"

    # 5) 再叠 xld 也仍然成功，且两个图层同时存在。
    both = runtime.view(
        "capture",
        {
            "view_id": view_id,
            "mode": "display",
            "layers": {"xld": {"enabled": True, "xld_ref": xld_ref}},
        },
    )
    assert both["ok"] is True, both.get("error")
    applied = {entry["layer"]: entry for entry in both["display"]["layers"]}
    assert applied["regions"]["ref"] == "SelectedRegions"
    assert applied["xld"]["ref"] == "CoinsXld"


def test_fix3_lifecycle_reports_restart_separately_from_unknown(
    runtime: controller.RuntimeController, workdir: Path
) -> None:
    """§5.3：Worker 重启后必须是 worker_restarted；没见过的 id 是 view_not_found。"""
    import halcon as ha  # noqa: PLC0415

    path = workdir / "m11_life.png"
    _make_byte_ramp(ha, path, width=64, height=48)
    opened = runtime.view(
        "open",
        {"image_path": str(path), "viewport_width": 64, "viewport_height": 48},
        image_path=path,
    )
    view_id = opened["view_id"]
    assert runtime.view("capture", {"view_id": view_id, "mode": "display"})["ok"] is True

    unknown = runtime.view("capture", {"view_id": "view_ffffffffffff", "mode": "display"})
    assert unknown["ok"] is False
    assert unknown["error"]["kind"] == "view_not_found", unknown["error"]
    assert unknown["status"] == "not_found"
    assert unknown["reason"] == "not_in_worker"

    # 杀掉 Worker：同一 view_id 现在必须归因为「重启」，而不是「从未存在」。
    runtime._kill()  # noqa: SLF001 - 与 M10 T10-4 的重启用例同一手法
    restarted = runtime.view("capture", {"view_id": view_id, "mode": "display"})
    assert restarted["ok"] is False
    assert restarted["error"]["kind"] == "view_expired", restarted["error"]
    assert restarted["status"] == "expired"
    assert restarted["reason"] == "worker_restarted", restarted


def test_fix4_global_alpha_changes_pixels(
    runtime: controller.RuntimeController, workdir: Path
) -> None:
    """§5.4：全局 alpha.value 必须真的改变渲染，且 1.0 与不设时完全一致。"""
    import halcon as ha  # noqa: PLC0415

    run = _view_fixture_run(runtime, workdir)
    run_id = run["run_id"]
    region_ref = f"{run_id}:SelectedRegions"

    view = runtime.view(
        "open",
        {
            "image_ref": f"{run_id}:Image",
            "run_id": run_id,
            "viewport_width": 300,
            "viewport_height": 300,
        },
    )
    view_id = view["view_id"]
    layers = {"regions": {"enabled": True, "region_ref": region_ref, "color": [0, 255, 0]}}

    opaque = runtime.view("capture", {"view_id": view_id, "mode": "display", "layers": layers})
    assert opaque["ok"] is True, opaque.get("error")
    alpha_entry = next(item for item in opaque["display"]["layers"] if item["layer"] == "alpha")
    assert alpha_entry["effective"] is True
    assert alpha_entry["value"] == 1.0

    transparent = runtime.view(
        "capture",
        {
            "view_id": view_id,
            "mode": "display",
            "layers": {**layers, "alpha": {"value": 0.3}},
        },
    )
    assert transparent["ok"] is True
    assert transparent["display"]["sha256"] != opaque["display"]["sha256"], (
        "全局 alpha 改变后像素必须变化；哈希相同说明只是回显没生效"
    )
    breakdown = next(
        item for item in transparent["display"]["layers"] if item["layer"] == "regions"
    )["alpha_breakdown"]
    assert breakdown["global"] == 0.3
    assert abs(breakdown["effective"] - 0.3) < 1e-9

    # 像素级复核：被 Region 覆盖的像素在 alpha 更小时应更接近原图。
    opaque_px = ha.read_image(str(opaque["display"]["path"]))
    soft_px = ha.read_image(str(transparent["display"]["path"]))
    plain = runtime.view(
        "capture", {"view_id": view_id, "mode": "display", "include_layers": False}
    )
    plain_px = ha.read_image(str(plain["display"]["path"]))
    changed_idx = None
    for row in range(0, 300, 7):
        for column in range(0, 300, 7):
            if int(ha.get_grayval(opaque_px, [row], [column])[0]) != int(
                ha.get_grayval(plain_px, [row], [column])[0]
            ):
                changed_idx = (row, column)
                break
        if changed_idx:
            break
    assert changed_idx is not None, "Region 图层没有改变任何像素，无法验证 alpha"
    row, column = changed_idx
    hard = int(ha.get_grayval(opaque_px, [row], [column])[0])
    soft = int(ha.get_grayval(soft_px, [row], [column])[0])
    base = int(ha.get_grayval(plain_px, [row], [column])[0])
    assert soft != hard
    assert abs(soft - base) <= abs(hard - base), (
        f"alpha 0.3 应比 alpha 1.0 更接近原图: base={base} hard={hard} soft={soft}"
    )
