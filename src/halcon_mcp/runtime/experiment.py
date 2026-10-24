"""M12 Worker 侧实现：Region 几何抽取与证据叠加图渲染（需要 ``halcon`` 绑定）。

职责边界与 M9/M10/M11 一致：

- **只读**：从 ObjectStore 里取已捕获的对象引用，不重新执行脚本、不改原始
  HObject，也不改用户的图像文件。
- **可离线复算**：Region 以游程编码（RLE）返回；面积/质心由
  :mod:`halcon_mcp.runtime.experiment_contract` 用纯 Python 复算，本机实测与
  HALCON ``area_center`` **逐位相同**，因此跨进程比较不需要重新拉起 HALCON。
- **不判定对错**：本模块只产出几何与图片；「是否通过」由契约层按 Golden 判定。

实测约束（HALCON 24.11.1.0）：

1. ``get_region_runs`` **不能**直接作用在对象数组上（报 ``#1501``），必须先
   ``select_obj`` 逐个取。
2. 未加载任何图像时，新建 Region 会被裁成空区域（实测 ``gen_rectangle1(290,...)``
   面积为 0）；重建 Golden 前必须先读图或 ``gen_image_const`` 建立尺寸上下文。
3. ``paint_region(..., 'margin')`` 只画边界，不会覆盖算法输入像素；叠加图永远
   在 ``compose3`` 出来的**副本**上绘制。
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from halcon_mcp.runtime.experiment_contract import (
    MAX_SHAPE_RUNS,
    MAX_SHAPES,
    ExperimentError,
    Shape,
)

# 叠加图配色（RGB）。刻意不用纯绿/纯红以外的高饱和色，方便在灰度硬币图上分辨。
COLOR_PREDICTED = (0, 220, 0)
COLOR_GOLDEN = (255, 140, 0)
COLOR_FALSE_POSITIVE = (255, 0, 0)
COLOR_MISSED = (0, 80, 255)
COLOR_SHIFTED = (255, 0, 255)

MAX_OVERLAY_BYTES = 32 * 1024 * 1024


def extract_shapes(
    ha: Any,
    objects: Any,
    *,
    max_shapes: int = MAX_SHAPES,
    max_runs: int = MAX_SHAPE_RUNS,
) -> list[dict[str, Any]]:
    """把一个 Region 对象数组抽成 ``Shape`` 字典列表（索引 1 起，保持原顺序）。"""
    try:
        total = int(ha.count_obj(objects))
    except Exception as exc:  # 不是 Region 对象数组
        raise ExperimentError(
            f"无法读取对象个数（需要 Region 对象数组）: {type(exc).__name__}: {exc}",
            kind="object_type_mismatch",
        ) from exc
    if total > max_shapes:
        raise ExperimentError(
            f"对象个数 {total} 超过单次评估上限 {max_shapes}；请先缩小检测范围",
            kind="too_many_objects",
        )
    shapes: list[dict[str, Any]] = []
    for index in range(1, total + 1):
        try:
            single = ha.select_obj(objects, index)
        except Exception as exc:
            raise ExperimentError(
                f"取第 {index} 个对象失败: {type(exc).__name__}: {exc}",
                kind="object_access_failed",
            ) from exc
        area_values = ha.area_center(single)
        area = int(area_values[0][0])
        row = float(area_values[1][0])
        column = float(area_values[2][0])
        circularity: float | None = None
        try:
            circularity = float(ha.circularity(single)[0])
        except Exception:
            circularity = None
        bbox_values = ha.smallest_rectangle1(single)
        bbox = (
            int(bbox_values[0][0]),
            int(bbox_values[1][0]),
            int(bbox_values[2][0]),
            int(bbox_values[3][0]),
        )
        runs: list[list[int]] = []
        reduced = False
        run_count = 0
        try:
            rows, begins, ends = ha.get_region_runs(single)
            run_count = len(rows)
            if run_count > max_runs:
                reduced = True
            else:
                runs = [
                    [int(r), int(b), int(e)] for r, b, e in zip(rows, begins, ends, strict=False)
                ]
        except Exception:
            # 取不到游程不算致命：降级为「面积+质心+bbox」，由契约层标 approx。
            reduced = True
        payload: dict[str, Any] = {
            "index": index,
            "area": area,
            "row": round(row, 6),
            "column": round(column, 6),
            "bbox": list(bbox),
            "reduced": reduced,
            "run_count": run_count,
        }
        if circularity is not None:
            payload["circularity"] = round(circularity, 6)
        if runs:
            payload["runs"] = runs
        shapes.append(payload)
    return shapes


def shapes_to_objects(ha: Any, shapes: Sequence[Mapping[str, Any]]) -> list[Any]:
    """把已保存的 Shape（RLE）重建成 HALCON Region 对象。

    调用方必须**先**读图或 ``gen_image_const``，否则新建 Region 会被裁成空区域
    （本机实测）。
    """
    objects: list[Any] = []
    for item in shapes:
        runs = item.get("runs") or []
        if not runs:
            continue
        rows = [int(run[0]) for run in runs]
        begins = [int(run[1]) for run in runs]
        ends = [int(run[2]) for run in runs]
        objects.append(ha.gen_region_runs(rows, begins, ends))
    return objects


def concat_objects(ha: Any, objects: Sequence[Any]) -> Any | None:
    """把多个单对象合并成一个对象数组（``concat_obj`` 需要两个输入）。"""
    if not objects:
        return None
    merged = objects[0]
    for item in objects[1:]:
        merged = ha.concat_obj(merged, item)
    return merged


def _as_gray_byte(ha: Any, image: Any) -> Any:
    """把输入图像转成**单通道 byte** 的绘制底图（绝不改原始对象）。

    叠加图逐通道绘制：``paint_region`` 在 3 通道图像上传入灰值元组时，本机实测
    **三个通道都会被写成同一个值**（传 ``[200,100,50]`` 得到 ``(50,50,50)``），
    颜色根本画不出来。因此这里先准备单通道底图，各颜色分别画到 R/G/B 三个副本，
    最后 ``compose3``——实测 ``(0,220,0)`` / ``(255,140,0)`` 均能精确复现。
    """
    channels = int(ha.count_channels(image)[0])
    dtype = str(ha.get_image_type(image)[0])
    if channels == 1:
        return image if dtype == "byte" else ha.convert_image_type(image, "byte")
    if channels == 3 and dtype == "byte":
        # 3 通道输入：取首通道作为灰度底图（只影响底图外观，不参与判定）。
        return ha.access_channel(image, 1)
    raise ExperimentError(
        f"叠加图只支持 1/3 通道图像；当前 {dtype}/{channels}ch。"
        "原始 Region 几何不受影响，请改用 inspect_runtime 读取原始像素",
        kind="unsupported_dtype",
    )


def _select_indices(ha: Any, objects: Any, indices: Sequence[int]) -> list[Any]:
    selected: list[Any] = []
    total = int(ha.count_obj(objects))
    for index in indices:
        if 1 <= int(index) <= total:
            selected.append(ha.select_obj(objects, int(index)))
    return selected


class _ColorCanvas:
    """按颜色逐通道绘制的画布：R/G/B 各一张单通道 byte 图，最后 compose3。"""

    def __init__(self, ha: Any, gray: Any) -> None:
        self.ha = ha
        self.gray = gray
        self.channels = [gray, gray, gray]

    def paint(self, region: Any | None, color: tuple[int, int, int]) -> None:
        if region is None:
            return
        for position, value in enumerate(color):
            self.channels[position] = self.ha.paint_region(
                region, self.channels[position], int(value), "margin"
            )

    def image(self) -> Any:
        return self.ha.compose3(*self.channels)


def render_overlay(
    ha: Any,
    *,
    image: Any,
    predicted: Any,
    golden_shapes: Sequence[Mapping[str, Any]],
    path: Path,
    highlight: Mapping[str, Sequence[int]] | None = None,
) -> dict[str, Any]:
    """把预测与 Golden 画在同一张图上，落盘 PNG 并回读校验。

    颜色约定（写进回执，避免 Agent 靠猜）：

    - 绿色 ``margin``：本次运行的预测 Region；
    - 橙色 ``margin``：独立 Golden 轮廓；
    - 红色 ``margin``：假阳性（预测里有、Golden 里没有）；
    - 蓝色 ``margin``：漏检（Golden 里有、预测里没有）；
    - 品红 ``margin``：位移（位置对不上）。
    """
    highlight = highlight or {}
    canvas = _ColorCanvas(ha, _as_gray_byte(ha, image))
    golden_objects = shapes_to_objects(ha, golden_shapes)
    golden_union = concat_objects(ha, golden_objects)
    canvas.paint(golden_union, COLOR_GOLDEN)
    predicted_count = int(ha.count_obj(predicted)) if predicted is not None else 0
    if predicted_count:
        canvas.paint(predicted, COLOR_PREDICTED)
    for key, color in (
        ("false_positive_indices", COLOR_FALSE_POSITIVE),
        ("missed_golden_indices", COLOR_MISSED),
        ("shifted_predicted_indices", COLOR_SHIFTED),
    ):
        indices = [int(value) for value in (highlight.get(key) or ())]
        if not indices:
            continue
        if key == "missed_golden_indices":
            targets = _select_indices(ha, golden_union, indices) if golden_union is not None else []
        else:
            targets = _select_indices(ha, predicted, indices) if predicted_count else []
        if targets:
            canvas.paint(concat_objects(ha, targets), color)
    rendered = canvas.image()
    path.parent.mkdir(parents=True, exist_ok=True)
    ha.write_image(rendered, "png", 0, str(path))
    size = path.stat().st_size
    if size > MAX_OVERLAY_BYTES:
        path.unlink(missing_ok=True)
        raise ExperimentError(
            f"叠加图 {size} B 超过上限 {MAX_OVERLAY_BYTES} B", kind="evidence_too_large"
        )
    import hashlib

    return {
        "path": str(path),
        "bytes": size,
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "width": int(ha.get_image_size(rendered)[0][0]),
        "height": int(ha.get_image_size(rendered)[1][0]),
        "channels": int(ha.count_channels(rendered)[0]),
        "colors": {
            "predicted": list(COLOR_PREDICTED),
            "golden": list(COLOR_GOLDEN),
            "false_positive": list(COLOR_FALSE_POSITIVE),
            "missed": list(COLOR_MISSED),
            "shifted": list(COLOR_SHIFTED),
        },
        "note": "叠加图绘制在 R/G/B 单通道副本上再 compose3；原始图像对象与原始文件都未被修改",
    }


def _stored_object(store: Any, job: Mapping[str, Any]) -> tuple[str, Any, Any]:
    """取出本次作业要用的 run、对象与图像（引用只在本 Worker 内有效）。"""
    run_id = str(job.get("run_id") or "")
    stored = store.get(run_id)
    if stored is None:
        reason = store.expired_reason(run_id) or "not_in_worker"
        raise ExperimentError(
            f"run {run_id} 的对象引用在本 Worker 中已失效（reason={reason}）",
            kind="object_expired",
        )
    object_name = str(job.get("object_name") or "SelectedRegions")
    item = stored.objects.get(object_name)
    if item is None:
        raise ExperimentError(
            f"run {run_id} 没有捕获对象 {object_name!r}；"
            f"可用: {sorted(stored.objects)}",
            kind="object_not_found",
        )
    image_name = str(job.get("image_name") or "Image")
    image_item = stored.objects.get(image_name)
    return object_name, item, image_item


def build_golden_shapes(
    ha: Any,
    image: Any,
    *,
    background_mask: int = 41,
    offset: float = 4.0,
    min_area: int = 1300,
    max_area: int = 2100,
    max_shapes: int = MAX_SHAPES,
) -> list[dict[str, Any]]:
    """用**独立于被测脚本**的管线生成 Golden 候选（median 背景 + 动态阈值）。

    刻意不复用 ``detect_coins.hdev`` 的 ``mean_image``/形态学参数：如果把算法
    自己的输出复制成真值，Golden 就只剩「自证」价值。本机实测该管线在
    ``test img.png`` 上稳定得到 16 枚、面积 1623–1771 px²，与 mean 管线的中心
    差别 < 2 px，但这是**独立测量**而不是同一算法的复读。

    返回的条目仍只是候选真值：必须经人工/独立 Agent 审核后才能把
    ``verified`` 置为 true（:class:`Golden` 的字段），否则判定降级为探索。
    """
    gray = image
    try:
        if int(ha.count_channels(image)[0]) > 1:
            gray = ha.rgb1_to_gray(image)
    except Exception:
        gray = image
    background = ha.median_image(gray, "circle", int(background_mask), "mirrored")
    dynamic = ha.dyn_threshold(gray, background, float(offset), "dark")
    filled = ha.fill_up(dynamic)
    connected = ha.connection(filled)
    selected = ha.select_shape(
        connected, "area", "and", int(min_area), int(max_area)
    )
    shapes = extract_shapes(ha, selected, max_shapes=max_shapes)
    # 用稳定顺序（按 row 再按 column）编号，保证同一幅图的 Golden 可复现。
    shapes.sort(key=lambda item: (round(float(item["row"]), 3), round(float(item["column"]), 3)))
    for position, item in enumerate(shapes, start=1):
        item["index"] = position
    return shapes


def handle_experiment_job(
    ha: Any, store: Any, job: Mapping[str, Any], *, output_dir: Path
) -> dict[str, Any]:
    """``kind="experiment"`` 的统一入口：``shapes`` / ``overlay`` / ``golden``。"""
    action = str(job.get("action") or "")
    if action == "golden":
        # golden 不需要 run 引用：可以直接读图像文件（受 allowed_roots 约束）。
        from halcon_mcp.runtime.contract import file_sha256

        image_path = Path(str(job.get("image_path") or ""))
        if not image_path.is_file():
            raise ExperimentError(f"图像文件不存在: {image_path}", kind="input_missing")
        image = ha.read_image(str(image_path))
        shapes = build_golden_shapes(
            ha,
            image,
            background_mask=int(job.get("background_mask") or 41),
            offset=float(job.get("offset") or 4.0) if job.get("offset") is not None else 4.0,
            min_area=int(job.get("min_area") or 1300),
            max_area=int(job.get("max_area") or 2100),
        )
        return {
            "ok": True,
            "image_path": str(image_path),
            "image_sha256": file_sha256(image_path),
            "image_width": int(ha.get_image_size(image)[0][0]),
            "image_height": int(ha.get_image_size(image)[1][0]),
            "count": len(shapes),
            "shapes": shapes,
            "method": "median_background_dyn_threshold",
            "pipeline": (
                "median_image(circle) → dyn_threshold('dark') → fill_up → connection "
                "→ select_shape(area)"
            ),
            "note": "候选真值：必须独立审核后才能作为精度验收依据",
        }
    object_name, item, image_item = _stored_object(store, job)
    if action == "shapes":
        shapes = extract_shapes(
            ha,
            item.value,
            max_shapes=int(job.get("max_shapes") or MAX_SHAPES),
            max_runs=int(job.get("max_runs") or MAX_SHAPE_RUNS),
        )
        return {
            "ok": True,
            "run_id": job.get("run_id"),
            "object_name": object_name,
            "object_type": item.object_type,
            "count": len(shapes),
            "shapes": shapes,
        }
    if action == "overlay":
        if image_item is None:
            raise ExperimentError(
                f"run {job.get('run_id')} 没有捕获图像对象 {job.get('image_name') or 'Image'!r}；"
                "生成叠加图需要原始 Image 作为底图",
                kind="object_not_found",
            )
        path = output_dir / str(job.get("filename") or "overlay.png")
        report = render_overlay(
            ha,
            image=image_item.value,
            predicted=item.value,
            golden_shapes=list(job.get("golden_shapes") or ()),
            path=path,
            highlight=job.get("highlight") or {},
        )
        report.update({"ok": True, "run_id": job.get("run_id"), "object_name": object_name})
        return report
    raise ExperimentError(
        f"未知 experiment action: {action!r}；可用: shapes / overlay",
        kind="invalid_request",
    )


def shape_summary(shapes: Sequence[Shape]) -> dict[str, Any]:
    """给回执用的几何摘要（不重复回显游程）。"""
    if not shapes:
        return {"count": 0, "areas": [], "rows": [], "columns": []}
    areas = [shape.area for shape in shapes]
    return {
        "count": len(shapes),
        "area_min": min(areas),
        "area_max": max(areas),
        "area_mean": round(sum(areas) / len(areas), 3),
        "radius_equivalent_mean": round(
            sum(math.sqrt(area / math.pi) for area in areas) / len(areas), 3
        ),
    }


__all__ = [
    "COLOR_FALSE_POSITIVE",
    "COLOR_GOLDEN",
    "COLOR_MISSED",
    "COLOR_PREDICTED",
    "COLOR_SHIFTED",
    "concat_objects",
    "extract_shapes",
    "handle_experiment_job",
    "render_overlay",
    "shape_summary",
    "shapes_to_objects",
]
