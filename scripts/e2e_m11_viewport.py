#!/usr/bin/env python
"""M11 端到端验证：Agent Viewport（打开→聚焦→放大→平移→查像素→取原尺寸 ROI）。

必须在装了官方绑定的 Runtime 环境里跑::

    .venv-runtime/Scripts/python.exe scripts/e2e_m11_viewport.py --workdir tmp/m11-e2e

每一步显式打印 PASS / FAIL / SKIP / UNVERIFIED，并写 JSON 证据；缺 HALCON 时
记 SKIP 并以退出码 0 结束（不伪造 PASS），断言失败时退出码 1。

覆盖：

- T11-V1 4000x3000：native_roi 宽高/逐像素/原图坐标一致，源文件 SHA-256 不变；
- T11-V2 focus + 连续 zoom ×2/×4/×8 + pan：视野/中心/正反映射无累计偏移；
- T11-V3 nearest 放大逐像素核对 + 缩小明确标注为重采样；
- T11-V4 Region/XLD/编号图层可见、定位正确、隐藏无残留、原始几何不变；
- T11-V5 focus(object,index,padding) 命中指定对象 + 边界/空对象/超范围/非整数中心；
- T11-V6 PNG 按**解码后的像素与类型**判定无损（8-bit / 16-bit / real 映射）；
- T11-V7 两次相同 run 的同视口结果一致，ROI 裁剪与图层不改算法数据；
- T11-V8 真实 MCP 会话（initialize→tools/list→tools/call）完成 open→focus→
  zoom→pan→inspect pixels→capture，并保留工具轨迹与图像内容块。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from halcon_mcp.runtime import tools as runtime_tools  # noqa: E402
from halcon_mcp.runtime.controller import (  # noqa: E402
    RuntimeController,
    RuntimeWorkerConfig,
    find_worker_python,
)
from halcon_mcp.writers.hdevelop import render_program  # noqa: E402

DEFAULT_SCRIPT = PROJECT_ROOT / "halcon test" / "detect_coins.hdev"
DEFAULT_IMAGE = PROJECT_ROOT / "halcon test" / "test img.png"
EXPECTED_COUNT = 16

_results: list[dict[str, Any]] = []


def _force_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")


def record(name: str, ok: bool, detail: str, **evidence: Any) -> bool:
    status = "PASS" if ok else "FAIL"
    _results.append({"name": name, "status": status, "detail": detail, "evidence": evidence})
    print(f"[{status}] {name} — {detail}")
    return ok


def skip(name: str, detail: str) -> None:
    _results.append({"name": name, "status": "SKIP", "detail": detail, "evidence": {}})
    print(f"[SKIP] {name} — {detail}")


def unverified(name: str, detail: str) -> None:
    _results.append({"name": name, "status": "UNVERIFIED", "detail": detail, "evidence": {}})
    print(f"[UNVERIFIED] {name} — {detail}")


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _script(workdir: Path, name: str, statements: tuple[str, ...]) -> Path:
    workdir.mkdir(parents=True, exist_ok=True)
    path = workdir / name
    path.write_text(render_program(statements=statements), encoding="utf-8", newline="\n")
    return path


# ---------------------------------------------------------------------------
# 素材
# ---------------------------------------------------------------------------


def _ramp_png(ha: Any, path: Path, width: int, height: int, alpha: float, beta: float) -> None:
    image = ha.gen_image_gray_ramp(alpha, beta, 20.0, 0, 0, width, height)
    ha.write_image(image, "png", 0, str(path))


def _rgb_png(ha: Any, path: Path, width: int = 240, height: int = 180) -> None:
    gray = ha.gen_image_gray_ramp(0.5, 0.3, 40.0, 0, 0, width, height)
    ha.write_image(ha.compose3(gray, gray, gray), "png", 0, str(path))


def _uint2_png(ha: Any, path: Path, width: int = 320, height: int = 240) -> None:
    image = ha.gen_image_const("uint2", width, height)
    rect = ha.gen_rectangle1(0, 0, height - 1, width - 1)
    image = ha.paint_region(rect, image, 40000, "fill")
    ha.set_grayval(image, [0, 1, 2, 3], [0, 1, 2, 3], [0, 1234, 32768, 65535])
    ha.write_image(image, "png", 0, str(path))


def _real_tiff(ha: Any, path: Path, width: int = 160, height: int = 120) -> None:
    gray = ha.gen_image_gray_ramp(0.0, 0.25, 10.0, 0, 0, width, height)
    real = ha.convert_image_type(gray, "real")
    ha.set_grayval(real, [0, 1, 2, 3], [0, 1, 2, 3], [-2.5, 0.0, 3.25, 250.0])
    ha.write_image(real, "tiff", 0, str(path))


def _region_script(workdir: Path, name: str = "e2e_m11_regions.hdev") -> Path:
    """硬币分割管线（与 detect_coins.hdev 同一套参数），留下 Image/Region/XLD。"""
    return _script(
        workdir,
        name,
        (
            f"read_image (Image, '{DEFAULT_IMAGE.as_posix()}')",
            "mean_image (Image, MeanImage, 51, 51)",
            "dyn_threshold (Image, MeanImage, RegionDyn, 5, 'dark')",
            "closing_circle (RegionDyn, RegionClosed, 2.0)",
            "fill_up (RegionClosed, RegionFilled)",
            "opening_circle (RegionFilled, RegionOpened, 1.0)",
            "connection (RegionOpened, ConnectedRegions)",
            "select_shape (ConnectedRegions, SelectedRegions, ['area','circularity'], "
            "'and', [900, 0.70], [1800, 1.0])",
            "gen_contour_region_xld (SelectedRegions, CoinsXld, 'border')",
        ),
    )


# ---------------------------------------------------------------------------
# T11-V1
# ---------------------------------------------------------------------------


def check_t11_v1(
    ctl: RuntimeController, ctx: runtime_tools.RuntimeToolContext, workdir: Path
) -> None:
    import halcon as ha

    image_path = workdir / "v1_big.png"
    _ramp_png(ha, image_path, 4000, 3000, 0.07, 0.05)
    sha_before = _sha(image_path)
    opened = runtime_tools.open_view(
        ctx, image_path=str(image_path), viewport_width=800, viewport_height=600
    )
    if not record(
        "T11-V1a 打开 4000x3000 原图并返回原图尺寸/dtype",
        opened.get("ok") is True
        and opened["source"]["width"] == 4000
        and opened["source"]["height"] == 3000
        and opened["source"]["dtype"] == "byte",
        f"view_id={opened.get('view_id')} source={opened.get('source')}",
    ):
        return
    captured = runtime_tools.capture_view(ctx, opened["view_id"], mode="both")
    roi = captured.get("native_roi") or {}
    ok = (
        captured.get("ok") is True
        and (roi.get("width"), roi.get("height")) == (800, 600)
        and roi.get("lossless") is True
        and (roi.get("roundtrip") or {}).get("pixels_equal") is True
    )
    decoded = ha.read_image(str(roi["path"])) if roi.get("path") else None
    expected = (
        ha.crop_rectangle1(
            ha.read_image(str(image_path)),
            roi["row1"],
            roi["column1"],
            roi["row2"],
            roi["column2"],
        )
        if decoded is not None
        else None
    )
    mismatch = -1
    if decoded is not None and expected is not None:
        grid = [
            (row, column)
            for row in range(0, roi["height"], 37)
            for column in range(0, roi["width"], 41)
        ]
        rows = [pair[0] for pair in grid]
        columns = [pair[1] for pair in grid]
        left = list(ha.get_grayval(decoded, rows, columns))
        right = list(ha.get_grayval(expected, rows, columns))
        mismatch = sum(1 for a, b in zip(left, right, strict=True) if a != b)
    record(
        "T11-V1b native_roi 宽高/逐像素/原图坐标一致（解码后与 crop_rectangle1 对比）",
        ok and mismatch == 0,
        f"roi=({roi.get('row1')},{roi.get('column1')})..({roi.get('row2')},{roi.get('column2')}) "
        f"{roi.get('width')}x{roi.get('height')} mismatch={mismatch} "
        f"roundtrip={roi.get('roundtrip', {}).get('pixels_equal')}",
        roi={k: roi.get(k) for k in ("row1", "column1", "row2", "column2", "width", "height")},
    )
    record(
        "T11-V1c 源 PNG 文件 SHA-256 未变",
        _sha(image_path) == sha_before and captured.get("source_file_unchanged") is True,
        f"sha={sha_before[:16]}",
    )
    record(
        "T11-V1d 1:1 视野标注 exact_native_1to1（不称重采样）",
        (captured.get("display") or {}).get("fidelity") == "exact_native_1to1",
        f"fidelity={(captured.get('display') or {}).get('fidelity')}",
    )


# ---------------------------------------------------------------------------
# T11-V2
# ---------------------------------------------------------------------------


def check_t11_v2(
    ctl: RuntimeController, ctx: runtime_tools.RuntimeToolContext, workdir: Path
) -> None:
    import halcon as ha

    image_path = workdir / "v2_drift.png"
    _ramp_png(ha, image_path, 4000, 3000, 0.07, 0.05)
    opened = runtime_tools.open_view(
        ctx,
        image_path=str(image_path),
        viewport_width=400,
        viewport_height=300,
        center_row=1500.0,
        center_column=2000.0,
    )
    view_id = opened["view_id"]
    centers: list[dict[str, float]] = []
    zooms: list[float] = []
    for _ in range(3):
        updated = runtime_tools.update_view(ctx, view_id, zoom_factor=2.0)
        centers.append(updated["view"]["center"])
        zooms.append(updated["view"]["zoom"])
    record(
        "T11-V2a 连续 zoom ×2/×4/×8 的中心不漂移",
        zooms == [2.0, 4.0, 8.0] and all(c == centers[0] for c in centers),
        f"zooms={zooms} centers={centers}",
    )
    captured = runtime_tools.capture_view(ctx, view_id, mode="both")
    geometry = captured.get("geometry") or {}
    roi = geometry.get("native_roi") or {}
    visible = geometry.get("visible_roi") or {}
    record(
        "T11-V2b 可见范围包含中心，ROI=viewport/zoom 且保真度标签正确",
        captured.get("ok") is True
        and (roi.get("width"), roi.get("height")) == (50, 38)
        and visible.get("row1") <= 1500.0 <= visible.get("row2")
        and visible.get("column1") <= 2000.0 <= visible.get("column2")
        and (geometry.get("display") or {}).get("fidelity") == "nearest_integer_upscale",
        f"roi={roi.get('width')}x{roi.get('height')} visible={visible} "
        f"fidelity={(geometry.get('display') or {}).get('fidelity')}",
    )
    first_pan = runtime_tools.update_view(ctx, view_id, pan_row=40.0, pan_column=-80.0)
    again = runtime_tools.update_view(ctx, view_id, pan_row=40.0, pan_column=-80.0)
    if not record(
        "T11-V2c0 第一次 pan 即按 zoom 换算（不依赖连续两次才正确）",
        math.isclose(first_pan["view"]["center"]["row"], 1500.0 + 40.0 / 8.0, abs_tol=1e-9),
        f"center={first_pan['view']['center']}",
    ):
        return
    expected_row = 1500.0 + 2 * 40.0 / 8.0
    expected_column = 2000.0 - 2 * 80.0 / 8.0
    record(
        "T11-V2c pan（显示像素）按 zoom 换算，两次累计精确相加",
        math.isclose(again["view"]["center"]["row"], expected_row, abs_tol=1e-9)
        and math.isclose(again["view"]["center"]["column"], expected_column, abs_tol=1e-9),
        f"center={again['view']['center']} expected=({expected_row}, {expected_column})",
    )


# ---------------------------------------------------------------------------
# T11-V3
# ---------------------------------------------------------------------------


def check_t11_v3(
    ctl: RuntimeController, ctx: runtime_tools.RuntimeToolContext, workdir: Path
) -> None:
    import halcon as ha

    image_path = workdir / "v3_nearest.png"
    _ramp_png(ha, image_path, 1200, 900, 0.07, 0.05)
    opened = runtime_tools.open_view(
        ctx, image_path=str(image_path), viewport_width=240, viewport_height=160
    )
    view_id = opened["view_id"]
    worst = 0
    fidelity_seen: dict[str, str] = {}
    for zoom in (1.0, 2.0, 4.0, 8.0):
        runtime_tools.update_view(ctx, view_id, zoom=zoom)
        captured = runtime_tools.capture_view(ctx, view_id, mode="both")
        display, roi = captured["display"], captured["native_roi"]
        fidelity_seen[str(zoom)] = display["fidelity"]
        display_image = ha.read_image(str(display["path"]))
        roi_image = ha.read_image(str(roi["path"]))
        grid = [
            (row, column)
            for row in range(0, display["height"], 11)
            for column in range(0, display["width"], 13)
        ]
        values = list(
            ha.get_grayval(
                display_image, [p[0] for p in grid], [p[1] for p in grid]
            )
        )
        expected = []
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
        worst = max(
            worst,
            sum(1 for a, b in zip(values, expected, strict=True) if a != b),
        )
    record(
        "T11-V3a ×1/×2/×4/×8 的每个显示像素都等于其原始采样值",
        worst == 0,
        f"不一致像素数（最差一轮）={worst} fidelity={fidelity_seen}",
    )
    refreshed = runtime_tools.capture_view(ctx, view_id, mode="native_roi")
    record(
        "T11-V3b 放大后再取 native_roi 仍与原图逐点一致（不累计重采样）",
        refreshed.get("ok") is True
        and refreshed["native_roi"]["lossless"] is True
        and refreshed["native_roi"]["roundtrip"]["pixels_equal"] is True,
        f"roi={refreshed['native_roi']['width']}x{refreshed['native_roi']['height']}",
    )
    runtime_tools.update_view(ctx, view_id, zoom=0.5)
    downscaled = runtime_tools.capture_view(ctx, view_id, mode="display")
    record(
        "T11-V3c 缩小图明确标注为 display（重采样，不称原始无损）",
        downscaled["display"]["fidelity"] == "nearest_resampled_downscale"
        and downscaled["display"]["resampled"] is True
        and downscaled["display"]["lossless_vs_source"] is False,
        f"fidelity={downscaled['display']['fidelity']} "
        f"note={downscaled['display']['note'][:60]}...",
    )


# ---------------------------------------------------------------------------
# T11-V4 / V5 / V7（共用一次真实 run）
# ---------------------------------------------------------------------------


def check_t11_v4(
    ctx: runtime_tools.RuntimeToolContext, coin: dict, workdir: Path
) -> None:
    import halcon as ha

    run_id = coin["run_id"]
    region_ref = f"{run_id}:SelectedRegions"
    xld_ref = f"{run_id}:CoinsXld"
    areas_before = runtime_tools.inspect_runtime(
        ctx, run_id, object_ref="SelectedRegions", metrics=["area"], limit=64
    )
    lengths_before = runtime_tools.inspect_runtime(
        ctx, run_id, object_ref="CoinsXld", metrics=["length"], limit=64
    )
    opened = runtime_tools.open_view(
        ctx, image_ref=f"{run_id}:Image", run_id=run_id,
        viewport_width=300, viewport_height=300,
    )
    view_id = opened["view_id"]
    runtime_tools.update_view(
        ctx, view_id, focus_object_ref=region_ref, focus_index=1,
        focus_padding=1.0, focus_run_id=run_id,
    )
    plain = runtime_tools.capture_view(ctx, view_id, mode="display")
    layered = runtime_tools.capture_view(
        ctx,
        view_id,
        mode="display",
        layers={
            "regions": {"enabled": True, "region_ref": region_ref,
                        "mode": "outline", "color": [0, 255, 0], "line_width": 2},
            "xld": {"enabled": True, "xld_ref": xld_ref, "color": [255, 0, 0]},
            "indices": {"enabled": True, "region_ref": region_ref, "font_size": 12},
        },
    )
    applied = {entry["layer"]: entry for entry in (layered.get("display") or {}).get("layers", [])}
    width = (plain.get("display") or {}).get("width", 0)
    height = (plain.get("display") or {}).get("height", 0)
    grid = [(row, column) for row in range(0, height, 7) for column in range(0, width, 7)]
    rows = [pair[0] for pair in grid]
    columns = [pair[1] for pair in grid]
    plain_values = list(ha.get_grayval(ha.read_image(str(plain["display"]["path"])), rows, columns))
    layered_values = list(
        ha.get_grayval(ha.read_image(str(layered["display"]["path"])), rows, columns)
    )
    changed = sum(1 for a, b in zip(plain_values, layered_values, strict=True) if a != b)
    hidden = runtime_tools.capture_view(
        ctx,
        view_id,
        mode="display",
        layers={"regions": {"enabled": False}, "xld": {"enabled": False},
                "indices": {"enabled": False}},
    )
    hidden_values = list(
        ha.get_grayval(ha.read_image(str(hidden["display"]["path"])), rows, columns)
    )
    record(
        "T11-V4a Region + XLD + 编号图层可见且都被应用",
        layered.get("ok") is True
        and applied.get("regions", {}).get("objects", 0) >= 1
        and applied.get("xld", {}).get("objects", 0) >= 1
        and applied.get("indices", {}).get("labels", 0) >= 1
        and changed > 0,
        f"applied={ {k: (v.get('objects'), v.get('labels')) for k, v in applied.items()} } changed_px={changed}",
    )
    record(
        "T11-V4b 隐藏图层后同一视野无残留（逐点等于无图层渲染）",
        hidden.get("ok") is True and hidden_values == plain_values,
        f"hidden_layers_included={hidden['display']['layers_included']} "
        f"diff={sum(1 for a, b in zip(hidden_values, plain_values, strict=True) if a != b)}",
    )
    areas_after = runtime_tools.inspect_runtime(
        ctx, run_id, object_ref="SelectedRegions", metrics=["area"], limit=64
    )
    lengths_after = runtime_tools.inspect_runtime(
        ctx, run_id, object_ref="CoinsXld", metrics=["length"], limit=64
    )
    record(
        "T11-V4c 原始 Region 面积 / XLD 浮点长度逐项不变",
        areas_after.get("objects") == areas_before.get("objects")
        and lengths_after.get("objects") == lengths_before.get("objects")
        and layered.get("source_objects_unchanged") is True,
        f"areas相等={areas_after.get('objects') == areas_before.get('objects')} "
        f"lengths相等={lengths_after.get('objects') == lengths_before.get('objects')}",
    )
    return view_id


def check_t11_v5(
    ctx: runtime_tools.RuntimeToolContext, coin: dict, view_id: str
) -> None:
    run_id = coin["run_id"]
    region_ref = f"{run_id}:SelectedRegions"
    listing = runtime_tools.inspect_runtime(
        ctx, run_id, object_ref="SelectedRegions", metrics=["center", "bbox"], limit=64
    )
    targets = listing.get("objects") or []
    record(
        "T11-V5a 硬币 Region 数量为 16（可逐对象 focus）",
        len(targets) == EXPECTED_COUNT,
        f"count={len(targets)}",
    )
    if len(targets) < 3:
        return
    target = targets[2]
    focused = runtime_tools.update_view(
        ctx, view_id, focus_object_ref=region_ref, focus_index=3,
        focus_padding=0.25, focus_run_id=run_id,
    )
    box = target["bbox"]
    center = focused.get("view", {}).get("center", {})
    visible = (focused.get("geometry") or {}).get("visible_roi", {})
    record(
        "T11-V5b focus(index=3) 命中第 3 个硬币的 bbox 且铺满视野",
        focused.get("ok") is True
        and focused["focus"]["index"] == 3
        and focused["focus"]["bbox"] == box
        and math.isclose(center.get("row", -1), (box[0] + box[2]) / 2.0, abs_tol=1e-6)
        and math.isclose(center.get("column", -1), (box[1] + box[3]) / 2.0, abs_tol=1e-6)
        and visible.get("row1", 1e9) <= box[0]
        and box[2] <= visible.get("row2", -1e9)
        and visible.get("column1", 1e9) <= box[1]
        and box[3] <= visible.get("column2", -1e9),
        f"bbox={box} center={center} zoom={focused.get('view', {}).get('zoom')}",
    )
    out_of_range = runtime_tools.update_view(
        ctx, view_id, focus_object_ref=region_ref, focus_index=9999, focus_run_id=run_id
    )
    missing = runtime_tools.update_view(
        ctx, view_id, focus_object_ref="NoSuchRegions", focus_run_id=run_id
    )
    record(
        "T11-V5c 超范围/不存在的对象给出明确错误类别",
        out_of_range.get("ok") is False
        and out_of_range["error"]["kind"] == "object_index_out_of_range"
        and missing.get("ok") is False
        and missing["error"]["kind"] == "object_not_found",
        f"range={out_of_range.get('error')} missing={missing.get('error')}",
    )
    fractional = runtime_tools.update_view(
        ctx, view_id, center_row=100.75, center_column=200.25
    )
    record(
        "T11-V5d 非整数中心坐标原样保留（不隐式取整）",
        fractional.get("ok") is True
        and fractional["view"]["center"] == {"row": 100.75, "column": 200.25},
        f"center={fractional.get('view', {}).get('center')}",
    )
    runtime_tools.update_view(
        ctx, view_id, center_row=0.0, center_column=0.0, zoom=1.0
    )
    edge = runtime_tools.capture_view(ctx, view_id, mode="both")
    native = edge["geometry"]["native_roi"]
    record(
        "T11-V5e 边界视野的 ROI 被裁到图像内并显式标注 clipped",
        edge.get("ok") is True
        and native["row1"] == 0
        and native["column1"] == 0
        and native["clipped_to_image"] is True,
        f"native_roi={native}",
    )


def check_t11_v7(
    ctx: runtime_tools.RuntimeToolContext, workdir: Path, coins: list[dict]
) -> None:
    import halcon as ha

    assert len(coins) == 2
    snapshots: list[dict[str, Any]] = []
    for coin in coins:
        run_id = coin["run_id"]
        ref = f"{run_id}:SelectedRegions"
        opened = runtime_tools.open_view(
            ctx, image_ref=f"{run_id}:Image", run_id=run_id,
            viewport_width=250, viewport_height=250,
        )
        view_id = opened["view_id"]
        runtime_tools.update_view(
            ctx, view_id, focus_object_ref=ref, focus_index=2,
            focus_padding=0.5, focus_run_id=run_id,
        )
        runtime_tools.update_view(ctx, view_id, zoom_factor=2.0)
        snapshots.append(runtime_tools.capture_view(ctx, view_id, mode="both"))
    left, right = snapshots
    same_view = (
        left["view"]["center"] == right["view"]["center"]
        and left["view"]["zoom"] == right["view"]["zoom"]
        and left["geometry"]["native_roi"] == right["geometry"]["native_roi"]
    )
    left_image = ha.read_image(str(left["display"]["path"]))
    right_image = ha.read_image(str(right["display"]["path"]))
    width, height = left["display"]["width"], left["display"]["height"]
    grid = [(row, column) for row in range(0, height, 17) for column in range(0, width, 19)]
    rows = [pair[0] for pair in grid]
    columns = [pair[1] for pair in grid]
    same_pixels = list(ha.get_grayval(left_image, rows, columns)) == list(
        ha.get_grayval(right_image, rows, columns)
    )
    record(
        "T11-V7a 两次相同 run 的同视口坐标/倍率/ROI/像素完全一致",
        same_view and same_pixels,
        f"center={left['view']['center']} zoom={left['view']['zoom']} "
        f"roi={left['geometry']['native_roi']} pixels_equal={same_pixels}",
    )
    untouched = all(
        runtime_tools.inspect_runtime(
            ctx, coin["run_id"], object_ref="SelectedRegions", metrics=["area"], limit=64
        ).get("ok")
        for coin in coins
    )
    areas_first = runtime_tools.inspect_runtime(
        ctx, coins[0]["run_id"], object_ref="SelectedRegions", metrics=["area"], limit=64
    )
    areas_second = runtime_tools.inspect_runtime(
        ctx, coins[1]["run_id"], object_ref="SelectedRegions", metrics=["area"], limit=64
    )
    record(
        "T11-V7b ROI 裁剪与图层渲染不修改算法数据（两次 run 面积一致）",
        untouched
        and [entry["area"] for entry in areas_first["objects"]]
        == [entry["area"] for entry in areas_second["objects"]],
        f"areas={[entry['area'] for entry in areas_first['objects']][:4]}...",
    )


# ---------------------------------------------------------------------------
# T11-V6
# ---------------------------------------------------------------------------


def check_t11_v6(
    ctl: RuntimeController, ctx: runtime_tools.RuntimeToolContext, workdir: Path
) -> None:
    import halcon as ha

    gray_path = workdir / "v6_gray8.png"
    _ramp_png(ha, gray_path, 400, 300, 0.07, 0.05)
    gray_view = runtime_tools.open_view(
        ctx, image_path=str(gray_path), viewport_width=400, viewport_height=300
    )
    gray = runtime_tools.capture_view(ctx, gray_view["view_id"], mode="both")
    record(
        "T11-V6a 8-bit 灰度 PNG 无损（解码类型与像素一致）",
        gray["native_roi"]["lossless"] is True
        and gray["native_roi"]["roundtrip"]["source_dtype"] == "byte"
        and gray["native_roi"]["roundtrip"]["pixels_equal"] is True,
        f"roundtrip={gray['native_roi']['roundtrip']}",
    )
    rgb_path = workdir / "v6_rgb8.png"
    _rgb_png(ha, rgb_path)
    rgb_view = runtime_tools.open_view(
        ctx, image_path=str(rgb_path), viewport_width=240, viewport_height=180
    )
    rgb = runtime_tools.capture_view(ctx, rgb_view["view_id"], mode="both")
    record(
        "T11-V6b 8-bit RGB PNG 无损（3 通道保留）",
        rgb["native_roi"]["preview_channels"] == 3
        and rgb["native_roi"]["lossless"] is True
        and rgb["native_roi"]["roundtrip"]["channels_match"] is True
        and rgb["native_roi"]["roundtrip"]["pixels_equal"] is True,
        f"channels={rgb['native_roi']['preview_channels']} "
        f"pixels_equal={rgb['native_roi']['roundtrip']['pixels_equal']}",
    )
    u2_path = workdir / "v6_gray16.png"
    _uint2_png(ha, u2_path)
    u2_view = runtime_tools.open_view(
        ctx, image_path=str(u2_path), viewport_width=320, viewport_height=240
    )
    u2 = runtime_tools.capture_view(ctx, u2_view["view_id"], mode="both")
    roi = u2["native_roi"]
    decoded = ha.read_image(str(roi["path"]))
    values = list(ha.get_grayval(decoded, [0, 1, 2, 3], [0, 1, 2, 3]))
    record(
        "T11-V6c 16-bit 灰度端到端解码：类型 uint2 与 65535 等值不变",
        roi["lossless"] is True
        and roi["roundtrip"]["decoded_dtype"] == "uint2"
        and values == [0, 1234, 32768, 65535],
        f"decoded_dtype={roi['roundtrip']['decoded_dtype']} values={values}",
    )
    real_path = workdir / "v6_real.tiff"
    _real_tiff(ha, real_path)
    real_view = runtime_tools.open_view(
        ctx, image_path=str(real_path), viewport_width=160, viewport_height=120
    )
    real = runtime_tools.capture_view(ctx, real_view["view_id"], mode="both")
    real_roi = real["native_roi"]
    mapping = real_roi.get("display_mapping") or {}
    record(
        "T11-V6d real 不伪造无损 PNG：返回声明映射的显示图 + 原始值提示",
        real_roi["lossless"] is False
        and real_roi["fidelity"] == "native_roi_linear_mapped"
        and mapping.get("kind") == "linear_minmax_to_byte"
        and mapping.get("source_dtype") == "real"
        and mapping.get("lossless") is False
        and str(ha.get_image_type(ha.read_image(str(real_roi["path"])))[0]) == "byte",
        f"fidelity={real_roi['fidelity']} mapping={ {k: mapping.get(k) for k in ('kind','source_dtype','source_min','source_max')} }",
    )


# ---------------------------------------------------------------------------
# T11-V8：真实 MCP 会话
# ---------------------------------------------------------------------------


def _mcp_server_python() -> Path:
    venv = PROJECT_ROOT / ".venv" / "Scripts" / "python.exe"
    if not venv.is_file():
        raise RuntimeError(f"找不到带 mcp SDK 的解释器: {venv}")
    probe = subprocess.run(
        [str(venv), "-c", "import mcp"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if probe.returncode != 0:
        raise RuntimeError(f"{venv} 无法 import mcp: {probe.stderr[-200:]}")
    return venv


def check_t11_v8(workdir: Path) -> None:
    """真实 MCP 会话完成 open→focus→zoom→pan→查像素→capture，并保留工具轨迹。"""
    runs_dir = workdir / "v8-runs"
    try:
        server_python = _mcp_server_python()
        worker_python = find_worker_python(None)
    except Exception as exc:
        skip("T11-V8 真实 MCP 工具轨迹", str(exc))
        return
    print(f"[info] mcp python = {server_python} / worker python = {worker_python}")
    proc = subprocess.Popen(
        [
            str(server_python),
            "-m",
            "halcon_mcp.cli.main",
            "--home",
            str(workdir / "v8-home"),
            "runtime",
            "serve",
            "--runs-dir",
            str(runs_dir),
            "--allow-root",
            str(PROJECT_ROOT),
            "--runtime-python",
            str(worker_python),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=str(PROJECT_ROOT),
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    replies: dict[int, Any] = {}
    raw_lines: list[str] = []
    trace: list[dict[str, Any]] = []
    next_id = 1

    def call(method: str, params: dict[str, Any] | None = None, *, record_trace: bool = True) -> Any:
        nonlocal next_id
        request_id = next_id
        next_id += 1
        message = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            message["params"] = params
        assert proc.stdin is not None and proc.stdout is not None
        proc.stdin.write(json.dumps(message, ensure_ascii=False).encode("utf-8") + b"\n")
        proc.stdin.flush()
        line = proc.stdout.readline().decode("utf-8", "replace")
        raw_lines.append(line)
        reply = json.loads(line)
        replies[request_id] = reply
        if record_trace:
            trace.append(
                {
                    "id": request_id,
                    "tool": (params or {}).get("name"),
                    "arguments": (params or {}).get("arguments"),
                    "content_types": [
                        block.get("type") for block in (reply.get("result") or {}).get("content", [])
                    ],
                }
            )
        return reply

    def payload_of(reply: dict[str, Any]) -> dict[str, Any]:
        for block in (reply.get("result") or {}).get("content", []):
            if block.get("type") == "text":
                return json.loads(block["text"])
        return {}

    try:
        call(
            "initialize",
            {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "e2e-m11", "version": "0"},
            },
            record_trace=False,
        )
        assert proc.stdin is not None
        proc.stdin.write(
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}).encode("utf-8")
            + b"\n"
        )
        proc.stdin.flush()
        listing = call("tools/list", {}, record_trace=False)
        names = sorted(tool["name"] for tool in listing["result"]["tools"])
        # M12 起 Runtime 为 11 工具；T11-V8a 断言的是「M11 三工具仍在且原五工具未丢」，
        # 不锁死总数（与 e2e_m9_runtime.py 的 T9-4a 同一做法，避免后续阶段反复改证据脚本）。
        m11_tools = {"open_view", "update_view", "capture_view"}
        m11_base_tools = {
            "validate_hdevelop",
            "run_hdevelop",
            "get_run_variables",
            "inspect_runtime",
            "release_runtime_objects",
        }
        record(
            "T11-V8a Runtime MCP 仍暴露 M11 八工具（原五 + Viewport 三；M12 起总数为 11）",
            (m11_tools | m11_base_tools) <= set(names),
            f"tools={names}",
            tools=names,
            m11_tools=sorted(m11_tools),
            m11_base_tools=sorted(m11_base_tools),
        )
        run_reply = call(
            "tools/call",
            {
                "name": "run_hdevelop",
                "arguments": {
                    "path": str(_region_script(workdir)),
                    "capture_iconic": ["Image", "SelectedRegions", "CoinsXld"],
                },
            },
        )
        run_payload = payload_of(run_reply)
        run_id = run_payload.get("run_id")
        if not record(
            "T11-V8b run_hdevelop 真实执行并捕获 Image/Region/XLD",
            run_payload.get("ok") is True
            and set((run_payload.get("object_refs") or {}).get("iconic") or [])
            >= {"Image", "SelectedRegions", "CoinsXld"},
            f"status={run_payload.get('status')} refs={(run_payload.get('object_refs') or {}).get('iconic')}",
            run_id=run_id,
        ):
            return
        opened = payload_of(
            call(
                "tools/call",
                {
                    "name": "open_view",
                    "arguments": {
                        "image_ref": f"{run_id}:Image",
                        "run_id": run_id,
                        "viewport_width": 400,
                        "viewport_height": 400,
                    },
                },
            )
        )
        view_id = opened.get("view_id")
        record(
            "T11-V8c open_view 建立视图并返回原图尺寸",
            opened.get("ok") is True and view_id and opened["source"]["width"] == 300,
            f"view_id={view_id} source={opened.get('source')}",
        )
        focused = payload_of(
            call(
                "tools/call",
                {
                    "name": "update_view",
                    "arguments": {
                        "view_id": view_id,
                        "focus_object_ref": f"{run_id}:SelectedRegions",
                        "focus_index": 1,
                        "focus_padding": 0.5,
                        "focus_run_id": run_id,
                    },
                },
            )
        )
        zoom = focused.get("view", {}).get("zoom")
        record(
            "T11-V8d update_view(focus) 定位到第 1 个硬币",
            focused.get("ok") is True and focused.get("focus", {}).get("index") == 1,
            f"focus={focused.get('focus', {}).get('bbox')} zoom={zoom}",
        )
        zoomed = payload_of(
            call(
                "tools/call",
                {"name": "update_view", "arguments": {"view_id": view_id, "zoom_factor": 2.0}},
            )
        )
        panned = payload_of(
            call(
                "tools/call",
                {
                    "name": "update_view",
                    "arguments": {"view_id": view_id, "pan_row": 12.0, "pan_column": -8.0},
                },
            )
        )
        record(
            "T11-V8e update_view(zoom ×2 / pan) 连续调整成功",
            zoomed.get("ok") is True
            and panned.get("ok") is True
            and math.isclose(panned["view"]["zoom"], (zoom or 0) * 2.0, rel_tol=1e-9),
            f"zoom={panned.get('view', {}).get('zoom')} center={panned.get('view', {}).get('center')}",
        )
        roi = payload_of(
            call("tools/call", {"name": "capture_view", "arguments": {"view_id": view_id, "mode": "native_roi"}})
        )
        native = roi.get("native_roi") or {}
        if native.get("path"):
            rows = [native["row1"], native["row1"] + native["height"] // 2]
            columns = [native["column1"], native["column1"] + native["width"] // 2]
            pixels = payload_of(
                call(
                    "tools/call",
                    {
                        "name": "inspect_runtime",
                        "arguments": {
                            "run_id": run_id,
                            "object_ref": "Image",
                            "metrics": ["pixels"],
                            "detail": "items",
                            "pixels": [[row, column] for row in rows for column in columns],
                        },
                    },
                )
            )
            values = [entry.get("value") for entry in (pixels.get("pixels") or {}).get("items", [])]
            record(
                "T11-V8f 仅用 MCP 工具按原图坐标查像素（无临时 Python 绘图代码）",
                pixels.get("ok") is True and len(values) == 4 and all(v is not None for v in values),
                f"pixels={values}",
            )
        capture_reply = call(
            "tools/call", {"name": "capture_view", "arguments": {"view_id": view_id, "mode": "both"}}
        )
        content_types = [
            block.get("type") for block in (capture_reply.get("result") or {}).get("content", [])
        ]
        record(
            "T11-V8g capture_view 同时返回 JSON 元数据与真实 PNG 图像内容块",
            content_types.count("image") >= 1 and "text" in content_types,
            f"content_types={content_types}",
            content_types=content_types,
        )
        pure = all(line.strip().startswith("{") for line in raw_lines if line.strip())
        record(
            "T11-V8h stdout 全程纯 JSON-RPC（诊断只在 stderr）",
            pure,
            f"stdout_lines={len(raw_lines)} non_protocol={sum(1 for line in raw_lines if line.strip() and not line.strip().startswith('{'))}",
        )
        trace_path = workdir / "t11-v8-tool-trace.json"
        trace_path.write_text(
            json.dumps(trace, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        record(
            "T11-V8i 工具轨迹已保留（可复核调用序列与参数）",
            len([item for item in trace if item["tool"]]) >= 6,
            f"trace={trace_path} tools={[item['tool'] for item in trace if item['tool']]}",
            trace_path=str(trace_path),
        )
    finally:
        if proc.stdin is not None:
            proc.stdin.close()
        stderr = proc.stderr.read() if proc.stderr is not None else b""
        proc.wait(timeout=180)
        (workdir / "t11-v8-stderr.log").write_bytes(stderr)


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M11 Agent Viewport 真实 HALCON 端到端验证")
    parser.add_argument("--workdir", type=Path, default=PROJECT_ROOT / "tmp" / "m11-e2e")
    parser.add_argument("--json", type=Path, default=None, help="写 JSON 证据")
    args = parser.parse_args(argv)
    _force_utf8_stdio()
    workdir = args.workdir.resolve()
    workdir.mkdir(parents=True, exist_ok=True)

    try:
        python = find_worker_python(None)
    except Exception as exc:
        skip("T11-0 Runtime 解释器", str(exc))
        _write(args.json, workdir)
        return 0
    record("T11-0 Runtime 解释器", True, f"已找到装了绑定的解释器: {python}")

    script_sha_before = _sha(DEFAULT_SCRIPT)
    image_sha_before = _sha(DEFAULT_IMAGE)
    config = RuntimeWorkerConfig(
        python=python,
        home=workdir / "home",
        runs_dir=workdir / "runs",
        work_dir=workdir / "work",
    )
    ctl = RuntimeController(config)
    ctx = runtime_tools.RuntimeToolContext(controller=ctl, runs_dir=config.resolved_runs_dir())
    try:
        region_script = _region_script(workdir)
        coins: list[dict[str, Any]] = []
        for index in (1, 2):
            coin = runtime_tools.run_hdevelop(
                ctx,
                str(region_script),
                capture_iconic=["Image", "SelectedRegions", "CoinsXld"],
            )
            if not record(
                f"T11-0 基线执行 #{index}（Region/XLD 引用）",
                coin.get("ok") is True
                and len((coin.get("object_refs") or {}).get("iconic") or []) == 3,
                f"status={coin.get('status')} refs={(coin.get('object_refs') or {}).get('iconic')}",
                run_id=coin.get("run_id"),
            ):
                _write(args.json, workdir)
                return 1
            coins.append(coin)

        check_t11_v1(ctl, ctx, workdir)
        check_t11_v2(ctl, ctx, workdir)
        check_t11_v3(ctl, ctx, workdir)
        view_id = check_t11_v4(ctx, coins[0], workdir)
        check_t11_v5(ctx, coins[0], view_id)
        check_t11_v6(ctl, ctx, workdir)
        check_t11_v7(ctx, workdir, coins)
    finally:
        ctl.close()

    # T11-V8 必须独占一个 Worker（MCP 子进程自己拉起 Worker）。
    try:
        check_t11_v8(workdir)
    except Exception as exc:  # 协议层异常不该掩盖前面的证据
        record("T11-V8 真实 MCP 工具轨迹", False, f"{type(exc).__name__}: {exc}")

    record(
        "源文件只读（.hdev / .png 哈希未变）",
        _sha(DEFAULT_SCRIPT) == script_sha_before and _sha(DEFAULT_IMAGE) == image_sha_before,
        f"script={script_sha_before[:12]} image={image_sha_before[:12]}",
    )
    unverified(
        "T11-V8 视觉模型内部是否再次缩放",
        "本机只能证明 MCP 传输的是未缩放的 PNG；客户端/模型内部是否再缩放不可验证，"
        "因此不声称视觉模型逐像素查看了全图",
    )
    _write(args.json, workdir)
    failed = [item for item in _results if item["status"] == "FAIL"]
    print()
    print(
        f"PASS {sum(1 for item in _results if item['status'] == 'PASS')} / "
        f"FAIL {len(failed)} / SKIP {sum(1 for item in _results if item['status'] == 'SKIP')} / "
        f"UNVERIFIED {sum(1 for item in _results if item['status'] == 'UNVERIFIED')}"
    )
    return 1 if failed else 0


def _write(path: Path | None, workdir: Path) -> None:
    payload = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "workdir": str(workdir),
        "results": _results,
        "summary": {
            status: sum(1 for item in _results if item["status"] == status)
            for status in ("PASS", "FAIL", "SKIP", "UNVERIFIED")
        },
    }
    target = path or (workdir / "e2e-m11.json")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[info] 证据已写入 {target}")


if __name__ == "__main__":
    raise SystemExit(main())
