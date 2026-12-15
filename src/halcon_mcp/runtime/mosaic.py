"""显式 observe mosaic：只渲染有界显示副本，不展开循环或复制原尺寸像素。"""

from __future__ import annotations

import math
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from halcon_mcp.runtime.contract import ContractError
from halcon_mcp.runtime.observe import ObserveRequest
from halcon_mcp.runtime.viewport import (
    _display_ready,
    _linear_to_byte,
    _resolve_layer_object,
    _write_png,
)


def capture_mosaic(
    ha: Any, store: Any, job: Mapping[str, Any], *, output_dir: Path
) -> dict[str, Any]:
    # Worker 再校验一次边界，不能依赖 MCP 入口已检查。
    budget = ObserveRequest(
        image="Images", aggregation="mosaic", layout=job.get("layout", "grid"),
        max_items=job.get("max_items", 6), max_pixels=job.get("max_pixels", 1024 * 1024),
        max_dimension=job.get("max_dimension", 1024),
    )
    _, _, images, _, count = _resolve_layer_object(
        ha, store, str(job["image_ref"]), expected="image"
    )
    if count < 1:
        raise ContractError("mosaic 的 image 数组为空", kind="object_not_found")
    shown = min(count, budget.max_items)
    columns = math.ceil(math.sqrt(shown))
    rows = math.ceil(shown / columns)
    side = min(budget.max_dimension, math.isqrt(budget.max_pixels))
    cell_width, cell_height = side // columns, side // rows
    width, height = cell_width * columns, cell_height * rows
    layers = job.get("layers") or {}
    overlays: dict[str, tuple[Any, Mapping[str, Any]]] = {}
    layer_receipts: list[dict[str, Any]] = []
    for name, ref_key, expected in (
        ("regions", "region_ref", "region"), ("xld", "xld_ref", "xld"),
    ):
        settings = layers.get(name) or {}
        if not settings.get("enabled"):
            continue
        _, _, obj, _, overlay_count = _resolve_layer_object(
            ha, store, str(settings[ref_key]), expected=expected
        )
        matched = overlay_count == count
        layer_receipts.append({
            "layer": name, "objects": overlay_count, "applied": matched,
            "reason": "index_matched" if matched else "object_count_mismatch",
        })
        if matched:
            overlays[name] = obj, settings
    alpha_settings = layers.get("alpha") or {}
    global_alpha = float(alpha_settings.get("value", 1.0)) if alpha_settings.get("enabled", True) else 1.0
    tiles = ha.gen_empty_obj()
    items = []
    for index in range(1, shown + 1):
        image = ha.select_obj(images, index)
        source_widths, source_heights = ha.get_image_size(image)
        source_width, source_height = int(source_widths[0]), int(source_heights[0])
        scale = min(cell_width / source_width, cell_height / source_height, 1.0)
        tile_width = max(1, int(source_width * scale))
        tile_height = max(1, int(source_height * scale))
        left, top = (cell_width - tile_width) // 2, (cell_height - tile_height) // 2
        # 先缩小再映射通道，避免创建源图尺寸的中间副本。
        source_dtype = str(ha.get_image_type(image)[0])
        channels = int(ha.count_channels(image)[0])
        channel_mapping = None
        if channels == 2:
            image = ha.access_channel(image, 1)
            channel_mapping = {
                "kind": "channel_reduced_to_png", "source_channels": 2,
                "preview_channels": 1, "used_channels": [1],
                "channel_truncated": True, "lossless": False,
            }
        resized = ha.zoom_image_size(image, tile_width, tile_height, "nearest_neighbor")
        display, mapping = _display_ready(ha, resized)
        if str(ha.get_image_type(display)[0]) == "uint2":
            display, value_mapping = _linear_to_byte(
                ha, display, source_channels=int(ha.count_channels(display)[0])
            )
            mapping = {**(mapping or {}), "value_mapping": value_mapping}
        if channel_mapping is not None:
            mapping = {**(mapping or {}), "channel_reduction": channel_mapping}
        window = ha.open_window(0, 0, cell_width, cell_height, 0, "invisible", "")
        try:
            ha.set_part(window, -top - 0.5, -left - 0.5,
                        cell_height - top - 0.5, cell_width - left - 0.5)
            ha.disp_obj(display, window)
            # 只改变坐标系，不生成原尺寸 Region mask 或仿射副本。
            row_scale, column_scale = source_height / tile_height, source_width / tile_width
            ha.set_part(window, (-top - 0.5) * row_scale, (-left - 0.5) * column_scale,
                        (cell_height - top - 0.5) * row_scale,
                        (cell_width - left - 0.5) * column_scale)
            for _, (obj, settings) in overlays.items():
                color = "#" + "".join(f"{int(value):02x}" for value in settings["color"])
                alpha = round(255 * float(settings.get("alpha", 1.0)) * global_alpha)
                ha.set_color(window, color + f"{alpha:02x}")
                ha.set_draw(window, "fill" if settings.get("mode") == "fill" else "margin")
                ha.set_line_width(window, int(settings.get("line_width", 2)))
                ha.disp_obj(ha.select_obj(obj, index), window)
            ha.set_font(window, "default-12")
            ha.disp_text(window, [str(index)], "window", [2], [2], "white",
                         ["box", "box_color", "shadow"], ["true", "black", "false"])
            tile = ha.dump_window_image(window)
        finally:
            ha.close_window(window)
        tiles = ha.concat_obj(tiles, tile)
        items.append({
            "index": index, "row": (index - 1) // columns * cell_height,
            "column": (index - 1) % columns * cell_width,
            "source_width": source_width, "source_height": source_height,
            "image_width": tile_width, "image_height": tile_height,
            "padding_top": top, "padding_left": left,
            "source_dtype": source_dtype, "source_channels": channels,
            "display_channels": 3, "display_mapping": mapping,
            "lossless_vs_source": False,
            "fidelity_note": "PNG 编码无损；缩放、通道变换或显示映射可能改变源像素值，详见 display_mapping。",
        })
    resampled = any(
        item["image_width"] != item["source_width"]
        or item["image_height"] != item["source_height"]
        for item in items
    )
    offsets_row = [item["row"] for item in items]
    offsets_column = [item["column"] for item in items]
    all_pixels = [-1] * shown
    canvas = ha.tile_images_offset(
        tiles, offsets_row, offsets_column,
        all_pixels, all_pixels, all_pixels, all_pixels, width, height,
    )
    path = output_dir / "mosaic.png"
    written = _write_png(ha, canvas, path)
    try:
        decoded = ha.read_image(str(path))
        equality = ha.compare_obj(canvas, decoded, 0)
        pixels_equal = bool(equality[0] if isinstance(equality, (list, tuple)) else equality)
    except Exception as exc:
        path.unlink(missing_ok=True)
        raise ContractError(
            f"mosaic PNG 无法完成全像素读回校验: {type(exc).__name__}: {str(exc)[:200]}",
            kind="png_roundtrip_failed",
        ) from exc
    if not pixels_equal:
        path.unlink(missing_ok=True)
        raise ContractError(
            "mosaic PNG 读回像素与拼接显示图不一致", kind="png_roundtrip_mismatch"
        )
    roundtrip = {
        "available": True, "format": "png", "pixels_equal": True,
        "method": "HALCON compare_obj(Epsilon=0) 全图像素、通道与 Domain 精确比较",
    }
    written["roundtrip"] = roundtrip
    return {
        "ok": True, "diagnostic": True, "aggregation": "mosaic", "layout": "grid",
        "total_items": count, "shown_items": shown, "truncated": shown < count,
        "max_items": budget.max_items, "items": items, "layers": layer_receipts,
        "budget": {
            "max_pixels": budget.max_pixels, "max_dimension": budget.max_dimension,
            "canvas_pixels": width * height, "tile_pixels": cell_width * cell_height,
            "retained_tile_pixels": shown * cell_width * cell_height,
            "roundtrip_pixels": width * height,
            "working_memory_pixel_equivalent_upper_bound": (
                shown * cell_width * cell_height + 2 * width * height + 3 * cell_width * cell_height
            ),
            "note": "新增拼图栅格与校验缓冲有界；Worker 已捕获的源图/几何引用不计入预算，不复制源尺寸 Region mask",
        },
        "display": {
            "width": width, "height": height, "preview_dtype": "byte",
            "preview_channels": 3, "format": "png", "png_lossless": True,
            "lossless_vs_source": False, "lossless_vs_final_preview_pixels": True,
            "resampled": resampled, "index_labels": list(range(1, shown + 1)), **written,
        },
        "note": (
            "最终诊断栅格以 PNG 无损编码，并以 HALCON 全图像素比较验证读回一致；"
            "源图可能经过缩放或明确声明的显示映射，不代表源像素无损，也不构成算法 PASS。"
            "细节用 inspect_runtime 或 open_view/capture_view。"
        ),
    }
