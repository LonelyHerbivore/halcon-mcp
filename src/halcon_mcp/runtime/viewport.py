"""M11 Agent Viewport：Worker 侧视图状态、原尺寸 ROI 与显示图层渲染。

本模块是 **Worker 侧**实现（真正调用 HALCON），只在装了 ``halcon`` 绑定的
Runtime 解释器里被导入；纯几何与契约在 :mod:`halcon_mcp.runtime.viewport_contract`。

渲染原则（每条都有本机实测基线 24.11.1.0 依据，见 ``M11-development.md``）：

1. **原图与源对象只读**：``crop_rectangle1`` / ``zoom_image_size`` / ``paint_gray``
   都返回新图像；图层永远画在副本上。capture 前后核对源文件 SHA-256 与图层所用
   Region/XLD 的几何签名，不一致就如实报错而不是掩盖。
2. **native_roi 不做任何重采样**：整数像素矩形直接裁剪，保留原采样网格与 dtype。
3. **display 的缩放只用 ``nearest_neighbor``**：本机实测输出像素 d 取自输入
   ``floor(d * in / out)``，与 ``viewport_contract.display_to_source`` 完全一致，
   因此「显示像素 → 原始采样值」可被逐点验证。缩小同样标注为重采样。
4. **PNG 只承诺它能原样表达的类型**：byte→8-bit、uint2→16-bit 无损（本机 WRITE
   + READ 往返实测位深不变）；real/int4/int2/direction 写 PNG 报 ``#9001``，
   必须走「线性映射到 byte 的显示图 + 声明映射 + 原始引用」，绝不静默归一。
5. **颜色叠加必须逐通道**：``paint_region`` 对 3 通道图像只接受与通道数相同的
   Grayval，且本机实测给 ``[r,g,b]`` 时三个通道最后都变成 ``b``。因此颜色叠加
   统一用「逐通道 ``paint_gray`` + ``compose3`` 重组」，实测三通道各自正确。
6. **文字（编号）只能经离屏窗口**：``dump_window_image`` 在窗口尺寸与图像尺寸
   一致、``set_part(-0.5,-0.5,h-0.5,w-0.5)`` 时像素完全一致（本机实测 2400/2400），
   因此文字模板从离屏窗口取图后按 mask 贴到显示图上，位置误差为 0 像素。
"""

from __future__ import annotations

import hashlib
import math
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from halcon_mcp.runtime.contract import (
    KIND_OBJECT_INDEX_OUT_OF_RANGE,
    KIND_OBJECT_NOT_FOUND,
    KIND_TYPE_MISMATCH,
    ContractError,
)
from halcon_mcp.runtime.viewport_contract import (
    KIND_CAPTURE_TOO_LARGE,
    KIND_LAYER_REQUIRED,
    KIND_UNSUPPORTED_DTYPE,
    KIND_VIEW_EXPIRED,
    KIND_VIEW_NOT_FOUND,
    LAYER_ALPHA,
    LAYER_IMAGE,
    LAYER_INDICES,
    LAYER_REGIONS,
    LAYER_XLD,
    MAX_CAPTURE_PIXELS,
    MAX_VIEWS,
    MODE_BOTH,
    MODE_NATIVE_ROI,
    PNG_NATIVE_CHANNELS,
    PNG_NATIVE_DTYPES,
    REGION_MODE_FILL,
    REGION_MODE_OUTLINE,
    ViewGeometry,
    ViewState,
    apply_pan,
    apply_zoom,
    channel_display_mapping,
    clamp_center,
    compute_geometry,
    enabled_layers,
    fit_zoom_and_center,
    linear_display_mapping,
    merge_layers,
    validate_layers,
)

# 单次 capture 最多渲染多少个编号（每个都要开一次离屏窗口）。
MAX_INDEX_LABELS = 64
# 单个 PNG 的字节上限：超过就明确拒绝，而不是把上百 MB 塞进 JSON-RPC。
MAX_PNG_BYTES = 48 * 1024 * 1024
# PNG 往返校验的采样像素数上限。
ROUNDTRIP_SAMPLES = 64

_IMAGE_CLASS = "image"
_REGION_CLASS = "region"
_XLD_PREFIX = "xld"


# ---------------------------------------------------------------------------
# 视图存储
# ---------------------------------------------------------------------------


@dataclass
class ViewEntry:
    """一个 view 的状态 + 它引用的真实 HALCON 对象（不复制像素）。"""

    state: ViewState
    image: Any
    # 图层来源对象（Region / XLD），按名称缓存，避免每次 capture 重新查表。
    objects: dict[str, Any] = field(default_factory=dict)


class ViewStore:
    """按 view_id 保存视图状态的 LRU（与 ObjectStore 同一套失效语义）。"""

    def __init__(self, max_views: int = MAX_VIEWS, epoch: str = "") -> None:
        self.max_views = max(1, max_views)
        self.epoch = epoch
        self._views: dict[str, ViewEntry] = {}
        self._order: list[str] = []
        self._expired: dict[str, str] = {}

    def put(self, entry: ViewEntry) -> list[str]:
        entry.state.epoch = self.epoch
        self._views[entry.state.view_id] = entry
        if entry.state.view_id in self._order:
            self._order.remove(entry.state.view_id)
        self._order.append(entry.state.view_id)
        evicted: list[str] = []
        while len(self._order) > self.max_views:
            oldest = self._order.pop(0)
            self._views.pop(oldest, None)
            self._remember(oldest, "evicted")
            evicted.append(oldest)
        return evicted

    def get(self, view_id: str) -> ViewEntry | None:
        entry = self._views.get(view_id)
        if entry is None:
            return None
        if view_id in self._order:
            self._order.remove(view_id)
            self._order.append(view_id)
        return entry

    def expired_reason(self, view_id: str) -> str | None:
        return self._expired.get(view_id)

    def view_ids(self) -> list[str]:
        return list(self._order)

    def size(self) -> int:
        return len(self._views)

    def remove(self, view_id: str) -> None:
        """移除单个视图并记为 released（关闭后同 id 查询应得 view_expired）。"""
        self._views.pop(view_id, None)
        if view_id in self._order:
            self._order.remove(view_id)
        self._remember(view_id, "released")

    def clear(self) -> list[str]:
        released = list(self._order)
        for view_id in released:
            self._remember(view_id, "released")
        self._views.clear()
        self._order.clear()
        return released

    def _remember(self, view_id: str, reason: str) -> None:
        self._expired[view_id] = reason
        while len(self._expired) > 64:
            self._expired.pop(next(iter(self._expired)), None)


def new_view_id(index: int) -> str:
    """``view_`` + 12 位十六进制（时间 + 序号，便于在同一会话内排序）。"""
    seed = f"{time.time_ns()}-{index}".encode()
    return "view_" + hashlib.sha256(seed).hexdigest()[:12]


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------


def _image_meta(ha: Any, image: Any) -> dict[str, Any]:
    width = int(ha.get_image_size(image)[0][0])
    height = int(ha.get_image_size(image)[1][0])
    return {
        "width": width,
        "height": height,
        "dtype": str(ha.get_image_type(image)[0]),
        "channels": int(ha.count_channels(image)[0]),
        "domain_area": int(ha.area_center(ha.get_domain(image))[0][0]),
    }


def _first(value: Any) -> Any:
    """HALCON 的「单值 tuple」在本机是长度为 1 的 list，这里统一取标量。"""
    if isinstance(value, (list, tuple)):
        return value[0] if value else 0
    return value


def _selected(ha: Any, obj: Any, index: int) -> Any:
    count = int(ha.count_obj(obj))
    if index < 1 or index > count:
        raise ContractError(
            f"对象索引 {index} 超出范围 1..{count}",
            kind=KIND_OBJECT_INDEX_OUT_OF_RANGE,
        )
    return ha.select_obj(obj, index)


def _const_image(ha: Any, dtype: str, width: int, height: int, value: float) -> Any:
    """生成常量图像（0 值可直接用 ``gen_image_const``，非 0 用 ``paint_region``）。"""
    image = ha.gen_image_const(dtype, width, height)
    if float(value) != 0.0:
        rect = ha.gen_rectangle1(0, 0, height - 1, width - 1)
        image = ha.paint_region(rect, image, float(value), "fill")
    return image


def _channels(ha: Any, image: Any) -> list[Any]:
    count = int(ha.count_channels(image)[0])
    if count == 1:
        return [image]
    return [ha.access_channel(image, index) for index in range(1, count + 1)]


def _compose(ha: Any, channels: Sequence[Any]) -> Any:
    if len(channels) == 1:
        return channels[0]
    if len(channels) == 2:
        return ha.compose2(channels[0], channels[1])
    if len(channels) == 3:
        return ha.compose3(channels[0], channels[1], channels[2])
    return ha.compose4(channels[0], channels[1], channels[2], channels[3])


def _color_for_dtype(color: int, dtype: str) -> float:
    """把 0..255 的显示色换算到目标 dtype 的满量程。

    实测：uint2 图像里写 255 是满量程的 0.4%，视觉上几乎全黑；因此 uint2 按
    ``value * 257`` 映射到 0..65535。real/int4 走显示映射后已是 byte，不在本支。
    """
    if dtype == "uint2":
        return float(int(color) * 257)
    return float(color)


def _blend_channel(ha: Any, channel: Any, color: int, alpha: float) -> Any:
    """单通道按 alpha 与常量颜色混合（alpha=1 时就是纯色）。"""
    dtype = str(ha.get_image_type(channel)[0])
    value = _color_for_dtype(color, dtype)
    if alpha >= 1.0:
        size = ha.get_image_size(channel)
        return _const_image(ha, dtype, int(size[0][0]), int(size[1][0]), value)
    base = ha.scale_image(channel, 1.0 - alpha, 0.0)
    tint = ha.scale_image(
        _const_image(
            ha,
            dtype,
            int(ha.get_image_size(channel)[0][0]),
            int(ha.get_image_size(channel)[1][0]),
            value,
        ),
        alpha,
        0.0,
    )
    return ha.add_image(base, tint, 1.0, 0.0)


def _paint_mask(
    ha: Any, base: Any, mask: Any, color: Sequence[int], alpha: float
) -> Any:
    """把 mask 覆盖区域按颜色与 alpha 画进 base（返回新图像，不改 base）。"""
    channels = _channels(ha, base)
    if len(channels) > 4:
        raise ContractError(
            f"图层叠加只支持 1..4 通道图像，当前 {len(channels)} 通道",
            kind=KIND_UNSUPPORTED_DTYPE,
        )
    painted: list[Any] = []
    for position, channel in enumerate(channels):
        value = color[position] if position < len(color) else color[-1]
        tinted = _blend_channel(ha, channel, int(value), float(alpha))
        source = ha.reduce_domain(tinted, mask)
        painted.append(ha.paint_gray(source, channel))
    return _compose(ha, painted)


# ---------------------------------------------------------------------------
# 源对象解析
# ---------------------------------------------------------------------------


def _load_image_source(
    ha: Any, job: Mapping[str, Any], store: Any
) -> tuple[Any, dict[str, Any]]:
    """按 ``image_path`` 或 ``image_ref`` 取得只读图像对象及来源元数据。"""
    path = (job.get("image_path") or "").strip()
    ref = (job.get("image_ref") or "").strip()
    if path:
        resolved = Path(path).expanduser()
        if not resolved.is_file():
            raise ContractError(
                f"图像文件不存在: {resolved}", kind="input_missing"
            )
        sha = hashlib.sha256(resolved.read_bytes()).hexdigest()
        image = ha.read_image(str(resolved))
        meta = _image_meta(ha, image)
        return image, {
            "kind": "file",
            "ref": str(resolved),
            "file": str(resolved),
            "sha256": sha,
            "run_id": None,
            **meta,
        }
    from halcon_mcp.runtime.contract import resolve_object_ref

    run_id, name = resolve_object_ref(job.get("run_id"), ref, label="image_ref")
    stored_run = store.get(run_id)
    if stored_run is None:
        raise ContractError(
            f"run {run_id} 的对象引用在本 Worker 中已失效"
            f"（reason={store.expired_reason(run_id) or 'not_in_worker'}）",
            kind=KIND_VIEW_EXPIRED,
        )
    item = stored_run.objects.get(name)
    if item is None:
        raise ContractError(
            f"run {run_id} 没有图标对象 {name!r}；可用: {sorted(stored_run.objects)}",
            kind=KIND_OBJECT_NOT_FOUND,
        )
    if item.object_type != "image":
        raise ContractError(
            f"image_ref 指向的 {name!r} 是 {item.object_type}，不是 image",
            kind=KIND_TYPE_MISMATCH,
        )
    image = item.value if item.count == 1 else ha.select_obj(item.value, 1)
    meta = _image_meta(ha, image)
    return image, {
        "kind": "object_ref",
        "ref": f"{run_id}:{name}",
        "file": None,
        "sha256": None,
        "run_id": run_id,
        **meta,
    }


def _resolve_layer_object(
    ha: Any, store: Any, ref: str, *, expected: str
) -> tuple[str, str, Any, Any, int]:
    """解析图层引用的 Region/XLD 对象（返回 run_id, name, 完整对象, 首个对象, 个数）。"""
    from halcon_mcp.runtime.contract import resolve_object_ref

    run_id, name = resolve_object_ref(None, ref, label="layer ref")
    stored_run = store.get(run_id)
    if stored_run is None:
        raise ContractError(
            f"run {run_id} 的对象引用已失效（reason={store.expired_reason(run_id) or 'not_in_worker'}）",
            kind=KIND_VIEW_EXPIRED,
        )
    item = stored_run.objects.get(name)
    if item is None:
        raise ContractError(
            f"run {run_id} 没有图标对象 {name!r}",
            kind=KIND_OBJECT_NOT_FOUND,
        )
    if item.object_type != expected:
        raise ContractError(
            f"图层引用的 {name!r} 是 {item.object_type}，需要 {expected}",
            kind=KIND_TYPE_MISMATCH,
        )
    first = item.value if item.count == 1 else ha.select_obj(item.value, 1)
    return run_id, name, item.value, first, item.count


def _object_signature(ha: Any, store: Any, layers: Mapping[str, Any]) -> dict[str, Any]:
    """图层所用源对象的几何签名，用于证明「渲染未改动原始几何」。"""
    signature: dict[str, Any] = {}
    for layer in (LAYER_REGIONS, LAYER_INDICES):
        ref = (layers.get(layer) or {}).get("region_ref")
        if not ref:
            continue
        try:
            _, _, obj, _, count = _resolve_layer_object(ha, store, str(ref), expected="region")
        except ContractError:
            continue
        areas = [int(value) for value in ha.area_center(obj)[0]]
        signature[f"{layer}:{ref}"] = {"count": count, "areas": areas[:64]}
    ref = (layers.get(LAYER_XLD) or {}).get("xld_ref")
    if ref:
        try:
            _, _, obj, _, count = _resolve_layer_object(ha, store, str(ref), expected="xld")
        except ContractError:
            count = 0
            obj = None
        if obj is not None:
            lengths = [round(float(value), 9) for value in ha.length_xld(obj)]
            signature[f"{LAYER_XLD}:{ref}"] = {"count": count, "lengths": lengths[:64]}
    return signature


# ---------------------------------------------------------------------------
# 图层绘制
# ---------------------------------------------------------------------------


def _region_mask_local(
    ha: Any, region: Any, *, row1: int, column1: int, height: int, width: int
) -> Any:
    """把源坐标 Region 变换到 ROI 局部网格（先裁剪再平移，不修改原对象）。"""
    rect = ha.gen_rectangle1(row1, column1, row1 + height - 1, column1 + width - 1)
    clipped = ha.intersection(region, rect)
    return ha.move_region(clipped, -row1, -column1)


def _xld_mask_local(
    ha: Any, contour: Any, *, row1: int, column1: int, height: int, width: int
) -> Any:
    """XLD → 轮廓像素 Region（``gen_region_contour_xld(margin)`` 会取整，见文档）。"""
    rim = ha.gen_region_contour_xld(contour, "margin")
    return _region_mask_local(ha, rim, row1=row1, column1=column1, height=height, width=width)


def _mask_image(ha: Any, mask: Any, height: int, width: int) -> Any:
    """mask 区域 → 1 通道 byte 指示图（255 = 命中），便于随 display 一起缩放。

    ``paint_gray`` 只作用于 Region 的**第一个**对象：多对象 mask（例如 16 枚硬币）
    若直接传入，指示图只保留第一个对象，叠加图就会只剩一圈轮廓（#34 复现）。
    指示图本身是二值的，先 ``union1`` 合并全部对象再画，几何完全等价。
    """
    blank = ha.gen_image_const("byte", width, height)
    white = _const_image(ha, "byte", width, height, 255.0)
    merged = ha.union1(mask) if int(ha.count_obj(mask)) > 1 else mask
    return ha.paint_gray(ha.reduce_domain(white, merged), blank)


def _resize_mask(ha: Any, mask_image: Any, width: int, height: int) -> Any:
    current = ha.get_image_size(mask_image)
    if int(current[0][0]) == width and int(current[1][0]) == height:
        return mask_image
    return ha.zoom_image_size(mask_image, width, height, "nearest_neighbor")


def _render_text_mask(ha: Any, text: str, *, font_size: int, dtype: str) -> tuple[Any, int, int]:
    """用离屏窗口渲染一行文字，返回 (指示图, 宽, 高)。"""
    probe = ha.open_window(0, 0, 8, 8, 0, "invisible", "")
    try:
        ha.set_font(probe, f"default-{int(font_size)}")
        ascent, descent, text_width, text_height = ha.get_string_extents(probe, text)
        width = max(4, int(float(text_width)) + 4)
        height = max(4, int(float(ascent) + float(descent)) + 4)
    finally:
        ha.close_window(probe)
    window = ha.open_window(0, 0, width, height, 0, "invisible", "")
    try:
        ha.set_font(window, f"default-{int(font_size)}")
        ha.set_color(window, "white")
        ha.set_part(window, -0.5, -0.5, height - 0.5, width - 0.5)
        ha.disp_text(window, [text], "image", [0], [0], "white", [], [])
        frame = ha.dump_window_image(window)
    finally:
        ha.close_window(window)
    channel = ha.access_channel(frame, 1) if int(ha.count_channels(frame)[0]) > 1 else frame
    mask = ha.threshold(channel, 1, 255)
    indicator = _mask_image(ha, mask, height, width)
    if dtype != "byte":
        blank = _const_image(ha, dtype, width, height, 0.0)
        white = _const_image(ha, dtype, width, height, 255.0)
        indicator = ha.paint_gray(ha.reduce_domain(white, mask), blank)
    return indicator, width, height


def _stamp_mask(
    ha: Any, base: Any, stamp: Any, *, row: int, column: int, color: Sequence[int], alpha: float
) -> Any:
    """把局部 stamp（byte 指示图）贴到 base 的 (row, column)（越界部分自动丢弃）。

    ``move_region`` 只在 Region 上平移，负坐标由它与整幅矩形求交后裁掉——
    比在图像上做仿射变换更直接，也不会引入插值。
    """
    size = ha.get_image_size(base)
    height, width = int(size[1][0]), int(size[0][0])
    text_region = ha.threshold(stamp, 1, 255)
    moved = ha.move_region(text_region, int(row), int(column))
    full = ha.gen_rectangle1(0, 0, height - 1, width - 1)
    clipped = ha.intersection(moved, full)
    if int(ha.area_center(clipped)[0][0]) == 0:
        return base
    return _paint_mask(ha, base, clipped, color, alpha)


def _draw_layers(
    ha: Any,
    store: Any,
    image: Any,
    layers: Mapping[str, Any],
    *,
    row1: int,
    column1: int,
    geometry: ViewGeometry,
    scale_row: float,
    scale_column: float,
) -> tuple[Any, list[dict[str, Any]]]:
    """在 display 网格上绘制 Region / XLD / 编号图层，返回 (新图像, 图层回执)。

    ``image`` 是已经缩放到 display 尺寸的图像；Region/XLD 的 mask 在 ROI 网格上
    生成后按同一 nearest 规则缩放到 display 网格，因此位置与像素来源一致。
    """
    applied: list[dict[str, Any]] = []
    enabled = enabled_layers(layers)
    dw, dh = geometry.display_width, geometry.display_height
    roi_h, roi_w = geometry.roi_height, geometry.roi_width
    # 全局 alpha 是**乘子**，不是独立图层：它按比例淡化所有叠加层（含编号），
    # 默认 1.0 时完全等价于旧行为。只回显不生效的开关会让 Agent 误判，因此这里
    # 必须真正参与每次 mix。
    alpha_settings = layers.get(LAYER_ALPHA) or {}
    global_alpha = float(alpha_settings.get("value", 1.0)) if alpha_settings.get("enabled", True) else 1.0
    global_alpha = min(1.0, max(0.0, global_alpha))

    def _layer_alpha(settings: Mapping[str, Any]) -> float:
        return float(settings.get("alpha", 1.0)) * global_alpha

    def _scaled_mask(mask_local: Any) -> Any:
        return _resize_mask(ha, _mask_image(ha, mask_local, roi_h, roi_w), dw, dh)

    if enabled.get(LAYER_REGIONS):
        settings = layers[LAYER_REGIONS]
        ref = settings.get("region_ref")
        if not ref:
            raise ContractError(
                "regions 图层已开启但没有 region_ref：无法确定画哪个 Region。"
                "请给 layers.regions.region_ref，或把 enabled 置为 false",
                kind=KIND_LAYER_REQUIRED,
            )
        _, name, obj, _, count = _resolve_layer_object(ha, store, str(ref), expected="region")
        mask_local = _region_mask_local(ha, obj, row1=row1, column1=column1, height=roi_h, width=roi_w)
        mask_display = _scaled_mask(mask_local)
        alpha = _layer_alpha(settings)
        if str(settings.get("mode") or REGION_MODE_OUTLINE) == REGION_MODE_FILL:
            image = _paint_mask(ha, image, ha.threshold(mask_display, 1, 255), settings["color"], alpha)
            drawn = "fill"
        else:
            # 轮廓：先按 display 网格求边界，避免放大前的 1 px 边界变成 8 px 粗带。
            rim = _outline_mask(
                ha, ha.threshold(mask_display, 1, 255),
                int(settings.get("line_width", 2)),
            )
            image = _paint_mask(ha, image, rim, settings["color"], alpha)
            drawn = "outline"
        applied.append(
            {
                "layer": LAYER_REGIONS,
                "enabled": True,
                "ref": f"{name}",
                "objects": count,
                "mode": drawn,
                "color": list(settings["color"]),
                "alpha": alpha,
                "alpha_breakdown": {
                    "layer": float(settings.get("alpha", 1.0)),
                    "global": global_alpha,
                    "effective": alpha,
                },
                "geometry_source": "object_ref（渲染只是显示层，真实几何见对象引用）",
            }
        )
    if enabled.get(LAYER_XLD):
        settings = layers[LAYER_XLD]
        ref = settings.get("xld_ref")
        if not ref:
            raise ContractError(
                "xld 图层已开启但没有 xld_ref：无法确定画哪条轮廓。"
                "请给 layers.xld.xld_ref，或把 enabled 置为 false",
                kind=KIND_LAYER_REQUIRED,
            )
        _, name, obj, _, count = _resolve_layer_object(ha, store, str(ref), expected="xld")
        mask_local = _xld_mask_local(ha, obj, row1=row1, column1=column1, height=roi_h, width=roi_w)
        mask_display = _scaled_mask(mask_local)
        alpha = _layer_alpha(settings)
        image = _paint_mask(
            ha,
            image,
            ha.threshold(mask_display, 1, 255),
            settings["color"],
            alpha,
        )
        applied.append(
            {
                "layer": LAYER_XLD,
                "enabled": True,
                "ref": f"{name}",
                "objects": count,
                "color": list(settings["color"]),
                "alpha": alpha,
                "alpha_breakdown": {
                    "layer": float(settings.get("alpha", 1.0)),
                    "global": global_alpha,
                    "effective": alpha,
                },
                "precision_note": (
                    "XLD 叠加先把亚像素轮廓按 Bresenham 取整为像素边缘再绘制；"
                    "亚像素坐标本身由 object_ref 持有，可用 inspect_runtime(contours) 取得"
                ),
            }
        )
    if enabled.get(LAYER_INDICES):
        settings = layers[LAYER_INDICES]
        ref = settings.get("region_ref")
        if not ref:
            raise ContractError(
                "indices 图层已开启但没有 region_ref：无法确定给哪些对象编号。"
                "请给 layers.indices.region_ref，或把 enabled 置为 false",
                kind=KIND_LAYER_REQUIRED,
            )
        _, name, obj, _, count = _resolve_layer_object(ha, store, str(ref), expected="region")
        boxes = ha.smallest_rectangle1(obj)
        rows = [int(value) for value in boxes[0]]
        columns = [int(value) for value in boxes[1]]
        rows2 = [int(value) for value in boxes[2]]
        columns2 = [int(value) for value in boxes[3]]
        centers = ha.area_center(obj)
        center_rows = [float(value) for value in centers[1]]
        center_columns = [float(value) for value in centers[2]]
        labels = 0
        skipped = 0
        offset = settings.get("offset") or [0, 0]
        label_alpha = _layer_alpha(settings)
        for index in range(1, count + 1):
            # 只给落在当前 ROI 内的对象编号；否则标签会贴到视野外。
            if not (
                rows2[index - 1] >= row1
                and rows[index - 1] < row1 + roi_h
                and columns2[index - 1] >= column1
                and columns[index - 1] < column1 + roi_w
            ):
                continue
            if labels >= MAX_INDEX_LABELS:
                skipped = count - labels
                break
            local_row = (center_rows[index - 1] - row1) * scale_row
            local_column = (center_columns[index - 1] - column1) * scale_column
            text = str(settings.get("format") or "#{index}").format(index=index)
            stamp, stamp_w, stamp_h = _render_text_mask(
                ha,
                text,
                font_size=int(settings.get("font_size", 16)),
                dtype=str(ha.get_image_type(image)[0]),
            )
            top = int(round(local_row - stamp_h / 2.0)) + int(offset[0])
            left = int(round(local_column - stamp_w / 2.0)) + int(offset[1])
            image = _stamp_mask(
                ha,
                image,
                stamp,
                row=top,
                column=left,
                color=settings["color"],
                alpha=label_alpha,
            )
            labels += 1
        applied.append(
            {
                "layer": LAYER_INDICES,
                "enabled": True,
                "ref": f"{name}",
                "objects": count,
                "labels": labels,
                "skipped_outside_roi_or_limit": skipped,
                "offset": list(offset),
                "alpha": label_alpha,
                "alpha_breakdown": {
                    "layer": float(settings.get("alpha", 1.0)),
                    "global": global_alpha,
                    "effective": label_alpha,
                },
                "note": "编号按对象质心放置；超出 ROI 的对象不编号",
            }
        )
    if not enabled.get(LAYER_IMAGE):
        # 原图层关闭：给出等尺寸黑底，其余图层仍可见（用于只看 overlay）。
        dtype = str(ha.get_image_type(image)[0])
        channels = int(ha.count_channels(image)[0])
        blank = _const_image(ha, dtype, dw, dh, 0.0)
        image = _compose(ha, [blank]) if channels == 1 else _compose(ha, [blank] * channels)
        applied.append({"layer": LAYER_IMAGE, "enabled": False, "note": "原图图层关闭，显示黑底"})
    if applied:
        applied.append(
            {
                "layer": LAYER_ALPHA,
                "enabled": bool(alpha_settings.get("enabled", True)),
                "value": global_alpha,
                "applied_as": "乘子（叠层与编号的 alpha 都乘这个系数）",
                "effective": True,
            }
        )
    return image, applied


def _outline_mask(ha: Any, mask_display: Any, line_width: int) -> Any:
    """display 网格上的轮廓 Region（线宽 > 1 用圆盘膨胀补足）。"""
    rim = ha.boundary(mask_display, "inner")
    width = int(line_width)
    if width <= 1:
        return rim
    return ha.dilation_circle(rim, width / 2.0)


# ---------------------------------------------------------------------------
# PNG 输出
# ---------------------------------------------------------------------------


def _needs_display_mapping(dtype: str, channels: int) -> bool:
    """该图像能否直接写 PNG：类型必须是 byte/uint2，通道必须是 1 或 3。

    通道数不能放宽到 ``<= 4``：HALCON ``write_image(..., 'png')`` 实测 2ch/4ch
    报 ``#9005``（Wrong number of image components for image output），放宽会把
    整条 capture 变成失败，而不是「降通道 + 声明」。
    """
    return dtype not in PNG_NATIVE_DTYPES or int(channels) not in PNG_NATIVE_CHANNELS


def _write_png(ha: Any, image: Any, path: Path) -> dict[str, Any]:
    path.parent.mkdir(parents=True, exist_ok=True)
    dtype = str(ha.get_image_type(image)[0])
    channels = int(ha.count_channels(image)[0])
    if _needs_display_mapping(dtype, channels):
        raise ContractError(
            f"图像类型 {dtype}/{channels}ch 不能无损写入 PNG；"
            "请使用显示映射图（display_mapping）或 object_ref + inspect_runtime 取原始值",
            kind=KIND_UNSUPPORTED_DTYPE,
        )
    ha.write_image(image, "png", 0, str(path))
    size = path.stat().st_size
    if size > MAX_PNG_BYTES:
        path.unlink(missing_ok=True)
        raise ContractError(
            f"PNG 体积 {size} B 超过上限 {MAX_PNG_BYTES} B；请缩小 roi 或降低 zoom",
            kind=KIND_CAPTURE_TOO_LARGE,
        )
    return {"path": str(path), "bytes": size, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def _verify_roundtrip(ha: Any, image: Any, path: Path) -> dict[str, Any]:
    """重新读回 PNG，核对尺寸、类型与采样像素值（证明位深往返，而非文件哈希）。"""
    source_size = ha.get_image_size(image)
    source_type = str(ha.get_image_type(image)[0])
    source_channels = int(ha.count_channels(image)[0])
    width, height = int(source_size[0][0]), int(source_size[1][0])
    try:
        reread = ha.read_image(str(path))
    except Exception as exc:
        return {
            "available": False,
            "error": f"{type(exc).__name__}: {str(exc)[:160]}",
        }
    reread_size = ha.get_image_size(reread)
    reread_type = str(ha.get_image_type(reread)[0])
    reread_channels = int(ha.count_channels(reread)[0])
    sample_rows: list[int] = []
    sample_columns: list[int] = []
    step = max(1, min(width, height) // 8)
    for row in range(0, height, step):
        for column in range(0, width, step):
            if len(sample_rows) >= ROUNDTRIP_SAMPLES:
                break
            sample_rows.append(row)
            sample_columns.append(column)
    equal: bool | None = None
    checked = 0
    if sample_rows:
        original = [float(value) for value in ha.get_grayval(image, sample_rows, sample_columns)]
        decoded = [float(value) for value in ha.get_grayval(reread, sample_rows, sample_columns)]
        checked = len(original)
        equal = original == decoded
    return {
        "available": True,
        "size_match": (width, height) == (int(reread_size[0][0]), int(reread_size[1][0])),
        "dtype_match": source_type == reread_type,
        "channels_match": source_channels == reread_channels,
        "source_dtype": source_type,
        "decoded_dtype": reread_type,
        "checked_pixels": checked,
        "pixels_equal": equal,
        "method": "HALCON read_image 重新解码后逐点比较（不是文件哈希比较）",
    }


def _reduce_channels(ha: Any, image: Any) -> tuple[Any, dict[str, Any] | None]:
    """把 2/4+ 通道降到 PNG 可写的 1/3 通道，并给出显式声明。

    ``write_image(..., 'png')`` 实测只接受 1 或 3 通道（2ch/4ch 报 ``#9005``）。
    降通道是**取舍**，不猜语义：2ch 取第 1 通道，4+ch 取前 3 通道；dtype 不变，
    因此被保留的通道仍是无损的，只是「完整通道集」不完整。
    """
    channels = int(ha.count_channels(image)[0])
    if channels in PNG_NATIVE_CHANNELS:
        return image, None
    used = [1] if channels == 2 else [1, 2, 3]
    parts = [ha.access_channel(image, index) for index in used]
    return _compose(ha, parts), channel_display_mapping(
        source_channels=channels, used_channels=used
    )


def _linear_to_byte(ha: Any, image: Any, *, source_channels: int) -> tuple[Any, dict[str, Any]]:
    """按 domain 的 min/max 把每个通道线性映射到 byte（非原生 dtype 的显示图）。"""
    dtype = str(ha.get_image_type(image)[0])
    domain = ha.get_domain(image)
    low, high, _ = ha.min_max_gray(domain, image, 0)
    source_min = float(low[0])
    source_max = float(high[0])
    if not (math.isfinite(source_min) and math.isfinite(source_max)):
        raise ContractError(
            f"图像含 NaN/Inf（本机实测 min_max_gray 返回 {source_min}..{source_max}），"
            "无法生成线性显示映射；请先用 valid 区域或改用 object_ref + inspect_runtime",
            kind=KIND_UNSUPPORTED_DTYPE,
        )
    mapping = linear_display_mapping(
        source_min=source_min, source_max=source_max, dtype=dtype, channels=source_channels
    )
    total_channels = int(ha.count_channels(image)[0])
    converted: list[Any] = []
    for index in range(1, total_channels + 1):
        channel = image if total_channels == 1 else ha.access_channel(image, index)
        scaled = ha.scale_image(channel, mapping["scale"], mapping["offset"])
        # 实测：convert_image_type → byte 会自动钳到 [0,255]（-5→0，300→255）并四舍五入，
        # 因此这里直接转换即可；中间再转 int4 反而会把越界值留在范围内再被截断成错值。
        converted.append(ha.convert_image_type(scaled, "byte"))
    display = converted[0] if len(converted) == 1 else _compose(ha, converted)
    return display, mapping


def _display_ready(ha: Any, image: Any) -> tuple[Any, dict[str, Any] | None]:
    """把任意图像转成「能写 PNG」的显示图，并给出**显式**映射元数据。

    三种情况，全部声明、不静默：

    1. 已是原生（byte/uint2 且 1/3 通道）：原样返回，映射为 ``None``（无需映射）；
    2. 原生 dtype 但 2/4+ 通道：降通道后仍是原生 dtype，被保留的通道**无损**；
    3. 非原生 dtype：先降通道（如需），再按 min/max 线性映射到 byte。
    """
    dtype = str(ha.get_image_type(image)[0])
    source_channels = int(ha.count_channels(image)[0])
    reduced, channel_map = _reduce_channels(ha, image)
    if dtype in PNG_NATIVE_DTYPES:
        if channel_map is None:
            return reduced, None
        channel_map["source_dtype"] = dtype
        channel_map["lossless_for_retained_channels"] = True
        return reduced, channel_map
    display, mapping = _linear_to_byte(ha, reduced, source_channels=source_channels)
    if channel_map is not None:
        mapping["channel_reduction"] = channel_map
        mapping["channel_truncated"] = True
    return display, mapping


# ---------------------------------------------------------------------------
# 作业入口
# ---------------------------------------------------------------------------


class ViewLookupError(ContractError):
    """视图查找失败，带可机读的 ``reason``（供调用方区分重启与未知 id）。"""

    def __init__(self, message: str, *, kind: str, reason: str) -> None:
        super().__init__(message, kind=kind)
        self.reason = reason


def _expired(kind: str, message: str, **extra: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "ok": False,
        "status": "expired",
        "error": {"kind": kind, "message": message},
    }
    payload.update(extra)
    return payload


def _require_view(store: ViewStore, job: Mapping[str, Any]) -> ViewEntry:
    """取出 view；失败时区分「Worker 重启」「已失效」「从未存在」。

    M10 的对象引用用 ``expected_epoch`` 区分重启与未知引用，这里沿用同一套语义：
    controller 在 open 成功后记住该 view 的 epoch，后续调用把它带回来；epoch 不匹配
    就是 ``worker_restarted``，而不是含糊的 ``not_in_worker``。没有 epoch 信息
    （例如新会话里的旧 id）才归为 ``view_not_found``——本 Worker 确实没见过它。
    """
    view_id = str(job.get("view_id") or "")
    entry = store.get(view_id)
    if entry is not None:
        return entry
    expected = str(job.get("expected_epoch") or "")
    current = store.epoch
    if expected and current and expected != current:
        raise ViewLookupError(
            f"view {view_id} 属于另一个 Worker（epoch={expected[:8]}…，当前 {current[:8]}…），"
            "Worker 重启后视图状态不保留；请重新 open_view",
            kind=KIND_VIEW_EXPIRED,
            reason="worker_restarted",
        )
    known = store.expired_reason(view_id)
    if known:
        raise ViewLookupError(
            f"view {view_id} 在本 Worker 中已失效（reason={known}）",
            kind=KIND_VIEW_EXPIRED,
            reason=known,
        )
    raise ViewLookupError(
        f"view {view_id} 不存在于本 Worker（从未创建或被重启清空）；"
        f"当前可用视图: {store.view_ids()}",
        kind=KIND_VIEW_NOT_FOUND,
        reason="not_in_worker",
    )


def _lookup_failure(exc: ContractError, *, view_id: str, known_views: list[str]) -> dict[str, Any]:
    """把 ViewLookupError 变成稳定的回执：kind + reason 都可机读。"""
    extra: dict[str, Any] = {"view_id": view_id, "known_views": known_views}
    reason = getattr(exc, "reason", None)
    if reason:
        extra["reason"] = reason
    payload = _expired(exc.kind, str(exc), **extra)
    if exc.kind == KIND_VIEW_NOT_FOUND:
        payload["status"] = "not_found"
    return payload


def open_view(ha: Any, store: Any, views: ViewStore, job: Mapping[str, Any]) -> dict[str, Any]:
    """建立视图：记录原图尺寸/dtype/中心/zoom/视口/图层，返回 view_id。"""
    image, source = _load_image_source(ha, job, store)
    meta = _image_meta(ha, image)
    viewport_width = int(job.get("viewport_width") or 800)
    viewport_height = int(job.get("viewport_height") or 600)
    center_row = job.get("center_row")
    center_column = job.get("center_column")
    if center_row is None or center_column is None:
        center_row = (meta["height"] - 1) / 2.0
        center_column = (meta["width"] - 1) / 2.0
    center_row, center_column = clamp_center(
        float(center_row), float(center_column), width=meta["width"], height=meta["height"]
    )
    zoom = float(job.get("zoom") or 1.0)
    layers = merge_layers(base=None, update=job.get("layers"))
    state = ViewState(
        view_id="",
        source_kind=source["kind"],
        source_ref=source["ref"],
        width=meta["width"],
        height=meta["height"],
        dtype=meta["dtype"],
        channels=meta["channels"],
        run_id=source.get("run_id"),
        source_file=source.get("file"),
        source_sha256=source.get("sha256"),
        center_row=center_row,
        center_column=center_column,
        zoom=zoom,
        viewport_width=viewport_width,
        viewport_height=viewport_height,
        layers=layers,
        epoch=views.epoch,
        created_at=time.time(),
        updated_at=time.time(),
    )
    state.view_id = new_view_id(views.size())
    geometry = compute_geometry(
        width=state.width,
        height=state.height,
        center_row=state.center_row,
        center_column=state.center_column,
        zoom=state.zoom,
        viewport_width=state.viewport_width,
        viewport_height=state.viewport_height,
        dtype=state.dtype,
    )
    evicted = views.put(ViewEntry(state=state, image=image))
    return {
        "ok": True,
        "view_id": state.view_id,
        "view": state.as_dict(),
        "geometry": geometry.as_dict(),
        "source": source,
        "evicted_views": evicted,
        "views_open": views.size(),
        "note": (
            "视图状态只存在于当前 Worker 进程；Worker 重启后 view_id 失效（view_expired）。"
            "原始图像对象与文件均未被修改。"
        ),
    }


def update_view(ha: Any, store: Any, views: ViewStore, job: Mapping[str, Any]) -> dict[str, Any]:
    """更新视野：center / pan / zoom / zoom_factor / focus / viewport / layers。"""
    view_id = str(job.get("view_id") or "")
    try:
        entry = _require_view(views, job)
    except ContractError as exc:
        return _lookup_failure(exc, view_id=view_id, known_views=views.view_ids())
    state = entry.state
    actions: list[str] = []
    # 图层先验证（不改状态）：校验失败时连 center/zoom 都不应被部分更新。
    candidate_layers: dict[str, Any] | None = None
    if job.get("layers"):
        candidates = merge_layers(base=state.layers, update=job["layers"])
        try:
            validate_layers(candidates)
        except ContractError as exc:
            return {
                "ok": False,
                "status": "failed",
                "view_id": view_id,
                "error": {"kind": exc.kind, "message": str(exc)},
                "actions": actions,
                "view": state.as_dict(),
                "note": "本次 layers 未写入视图状态；既有图层配置保持不变",
            }
        candidate_layers = candidates
    if job.get("center_row") is not None and job.get("center_column") is not None:
        state.center_row, state.center_column = clamp_center(
            float(job["center_row"]),
            float(job["center_column"]),
            width=state.width,
            height=state.height,
        )
        actions.append("center")
    if job.get("pan_row") is not None and job.get("pan_column") is not None:
        state.center_row, state.center_column = apply_pan(
            state.center_row,
            state.center_column,
            state.zoom,
            float(job["pan_row"]),
            float(job["pan_column"]),
        )
        state.center_row, state.center_column = clamp_center(
            state.center_row, state.center_column, width=state.width, height=state.height
        )
        actions.append("pan")
    if job.get("zoom") is not None:
        state.zoom = float(job["zoom"])
        actions.append("zoom")
    if job.get("zoom_factor") is not None:
        state.center_row, state.center_column, state.zoom = apply_zoom(
            state.center_row, state.center_column, state.zoom, float(job["zoom_factor"])
        )
        actions.append("zoom_factor")
    focus: dict[str, Any] | None = None
    if job.get("focus_object_ref"):
        try:
            focus = _focus(ha, store, state, job)
        except ContractError as exc:
            return _expired(
                exc.kind,
                str(exc),
                view_id=view_id,
                view=state.as_dict(),
                geometry=compute_geometry(
                    width=state.width,
                    height=state.height,
                    center_row=state.center_row,
                    center_column=state.center_column,
                    zoom=state.zoom,
                    viewport_width=state.viewport_width,
                    viewport_height=state.viewport_height,
                    dtype=state.dtype,
                ).as_dict(),
                note="focus 失败时视图状态保持不变（未部分更新）",
            )
        state.center_row = focus["center"]["row"]
        state.center_column = focus["center"]["column"]
        state.zoom = focus["zoom"]
        actions.append("focus")
    if job.get("viewport_width") and job.get("viewport_height"):
        state.viewport_width = int(job["viewport_width"])
        state.viewport_height = int(job["viewport_height"])
        actions.append("viewport")
    if candidate_layers is not None:
        state.layers = candidate_layers
        actions.append("layers")
    state.updated_at = time.time()
    geometry = compute_geometry(
        width=state.width,
        height=state.height,
        center_row=state.center_row,
        center_column=state.center_column,
        zoom=state.zoom,
        viewport_width=state.viewport_width,
        viewport_height=state.viewport_height,
        dtype=state.dtype,
    )
    payload: dict[str, Any] = {
        "ok": True,
        "view_id": state.view_id,
        "actions": actions,
        "view": state.as_dict(),
        "geometry": geometry.as_dict(),
        "note": (
            "视野更新只改视图状态；display 的实际像素在 capture_view 时按当前状态生成，"
            "原生对象与文件始终不变。"
        ),
    }
    if focus is not None:
        payload["focus"] = focus
    return payload


def _focus(ha: Any, store: Any, state: ViewState, job: Mapping[str, Any]) -> dict[str, Any]:
    """``focus(object_ref, index, padding)``：把某个 Region/XLD 铺满视野。"""
    ref = str(job["focus_object_ref"])
    from halcon_mcp.runtime.contract import resolve_object_ref

    run_id, name = resolve_object_ref(job.get("focus_run_id"), ref, label="focus_object_ref")
    stored_run = store.get(run_id)
    if stored_run is None:
        raise ContractError(
            f"run {run_id} 的对象引用已失效（reason={store.expired_reason(run_id) or 'not_in_worker'}）",
            kind=KIND_VIEW_EXPIRED,
        )
    item = stored_run.objects.get(name)
    if item is None:
        raise ContractError(
            f"run {run_id} 没有图标对象 {name!r}",
            kind=KIND_OBJECT_NOT_FOUND,
        )
    if item.object_type not in ("region", "xld"):
        raise ContractError(
            f"focus 只支持 region / xld 对象，{name!r} 是 {item.object_type}",
            kind=KIND_TYPE_MISMATCH,
        )
    if item.count < 1:
        raise ContractError(
            f"对象 {name!r} 不含任何对象，无法 focus（空对象）",
            kind=KIND_OBJECT_NOT_FOUND,
        )
    index = int(job.get("focus_index") or 1)
    single = _selected(ha, item.value, index)
    inclusive = item.object_type == "region"
    if inclusive:
        # 实测：单个 HObject 时 smallest_rectangle1 仍返回 4 个「单元素 tuple」，
        # 必须取 [0] 才能得到标量（直接 float(list) 会 TypeError）。
        box = [float(_first(value)) for value in ha.smallest_rectangle1(single)]
        area = int(ha.area_center(single)[0][0])
        if area == 0:
            raise ContractError(
                f"{name!r} 的第 {index} 个对象面积为 0，没有可聚焦的像素",
                kind=KIND_OBJECT_NOT_FOUND,
            )
    else:
        box = [float(_first(value)) for value in ha.smallest_rectangle1_xld(single)]
    padding = float(job.get("focus_padding", 0.1))
    center_row, center_column, zoom = fit_zoom_and_center(
        box_row1=box[0],
        box_column1=box[1],
        box_row2=box[2],
        box_column2=box[3],
        viewport_width=state.viewport_width,
        viewport_height=state.viewport_height,
        padding=padding,
        inclusive=inclusive,
    )
    center_row, center_column = clamp_center(
        center_row, center_column, width=state.width, height=state.height
    )
    return {
        "object_ref": f"{run_id}:{name}",
        "object_type": item.object_type,
        "index": index,
        "count": item.count,
        "bbox": box,
        "bbox_order": ["row1", "column1", "row2", "column2"],
        "padding": padding,
        "center": {"row": round(center_row, 9), "column": round(center_column, 9)},
        "zoom": round(zoom, 9),
        "note": (
            "focus 的 zoom 让 bbox（含 padding）铺满 viewport；"
            "bbox 越界时中心会夹到图像内，此时视野边缘可能包含图像外区域"
        ),
    }


def capture_view(
    ha: Any, store: Any, views: ViewStore, job: Mapping[str, Any], *, output_dir: Path
) -> dict[str, Any]:
    """生成 display 与/或 native_roi，落盘 PNG 并返回保真度与坐标映射。"""
    view_id = str(job.get("view_id") or "")
    try:
        entry = _require_view(views, job)
    except ContractError as exc:
        return _lookup_failure(exc, view_id=view_id, known_views=views.view_ids())
    state = entry.state
    # 先验证后提交：layers 先合并到局部变量并校验，只有整次 capture 真正成功
    # 才写回 ViewState。否则一次缺 *_ref 的请求会把非法图层永久留在状态里，
    # 让此后每次 display/both 都失败（M11 复验 §5.1）。
    candidate_layers = state.layers
    if job.get("layers"):
        try:
            candidate_layers = merge_layers(base=state.layers, update=job["layers"])
            validate_layers(candidate_layers)
        except ContractError as exc:
            return {
                "ok": False,
                "status": "failed",
                "view_id": view_id,
                "error": {"kind": exc.kind, "message": str(exc)},
                "view": state.as_dict(),
                "note": "本次 layers 未写入视图状态；既有图层配置保持不变",
            }
    previous_layers = state.layers
    state.layers = candidate_layers
    mode = str(job.get("mode") or "display")
    try:
        result = _capture_with_layers(
            ha,
            store,
            views,
            entry,
            job,
            output_dir=output_dir,
            view_id=view_id,
            mode=mode,
        )
    except Exception:
        # 渲染期异常（例如引用在合并后才失效）同样不能留下半套图层配置。
        state.layers = previous_layers
        raise
    if not result.get("ok"):
        # 结构化失败（ROI 越界、写盘失败、渲染拒绝…）也回滚：失败请求必须无副作用。
        state.layers = previous_layers
    return result


def _capture_with_layers(
    ha: Any,
    store: Any,
    views: ViewStore,
    entry: Any,
    job: Mapping[str, Any],
    *,
    output_dir: Path,
    view_id: str,
    mode: str,
) -> dict[str, Any]:
    state = entry.state
    max_pixels = int(job.get("max_pixels") or MAX_CAPTURE_PIXELS)
    geometry = compute_geometry(
        width=state.width,
        height=state.height,
        center_row=state.center_row,
        center_column=state.center_column,
        zoom=state.zoom,
        viewport_width=state.viewport_width,
        viewport_height=state.viewport_height,
        roi_override=job.get("roi"),
        dtype=state.dtype,
    )
    if geometry.pixel_count > max_pixels:
        return {
            "ok": False,
            "status": "rejected",
            "view_id": view_id,
            "error": {
                "kind": KIND_CAPTURE_TOO_LARGE,
                "message": (
                    f"请求的 ROI {geometry.roi_width}x{geometry.roi_height}="
                    f"{geometry.pixel_count} 像素超过 max_pixels={max_pixels}；"
                    "请提高 zoom（缩小 ROI）或显式给更小的 roi"
                ),
            },
            "geometry": geometry.as_dict(),
        }
    signature_before = _object_signature(ha, store, state.layers)
    payload: dict[str, Any] = {
        "ok": True,
        "view_id": view_id,
        "mode": mode,
        "source": state.as_dict()["source"],
        "view": state.as_dict(),
        "geometry": geometry.as_dict(),
        "layers_enabled": enabled_layers(state.layers),
        "coordinate_note": (
            "native_roi 为原图整数像素网格（无重采样）；display 是当前视野的呈现图，"
            "只有 fidelity=exact_native_1to1 时与原图逐像素一致"
        ),
    }
    layers_enabled = any(
        value for key, value in enabled_layers(state.layers).items() if key != LAYER_IMAGE
    )
    include_layers = bool(job.get("include_layers", True))
    draw_layers = include_layers and layers_enabled

    try:
        roi_image = ha.crop_rectangle1(
            entry.image, geometry.roi_row1, geometry.roi_column1,
            geometry.roi_row2, geometry.roi_column2,
        )
    except Exception as exc:  # 裁剪失败必须结构化说明
        return {
            "ok": False,
            "view_id": view_id,
            "error": {
                "kind": "crop_failed",
                "message": f"{type(exc).__name__}: {str(exc)[:200]}",
            },
            "geometry": geometry.as_dict(),
        }
    payload["native_roi"] = _capture_native_roi(
        ha,
        roi_image,
        geometry=geometry,
        state=state,
        output_dir=output_dir,
        wanted=mode in (MODE_NATIVE_ROI, MODE_BOTH),
    )
    if mode in ("display", MODE_BOTH):
        payload["display"] = _capture_display(
            ha,
            store,
            roi_image,
            geometry=geometry,
            state=state,
            output_dir=output_dir,
            draw_layers=draw_layers,
            paint_layers=_paint_layers_receipt(draw_layers, include_layers, state),
        )
    signature_after = _object_signature(ha, store, state.layers)
    payload["source_objects_unchanged"] = signature_before == signature_after
    payload["object_signature"] = {"before": signature_before, "after": signature_after}
    if state.source_file:
        try:
            current = hashlib.sha256(Path(state.source_file).read_bytes()).hexdigest()
        except OSError as exc:
            current = f"unreadable: {type(exc).__name__}"
        payload["source_file_unchanged"] = current == state.source_sha256
        payload["source_file_sha256_now"] = current
    if not payload.get("source_objects_unchanged"):
        payload["ok"] = False
        payload["error"] = {
            "kind": "source_modified",
            "message": "渲染过程中源 Region/XLD 几何发生变化，拒绝把本次结果当作只读预览",
        }
    payload["views_open"] = views.size()
    return payload


def _paint_layers_receipt(
    draw_layers: bool, include_layers: bool, state: ViewState
) -> dict[str, Any]:
    if not include_layers:
        return {"included": False, "reason": "include_layers=false（请求未叠加图层）"}
    if not draw_layers:
        return {"included": False, "reason": "没有启用的叠加图层（只显示原图）"}
    return {"included": True, "layers": dict(state.layers)}


def _capture_native_roi(
    ha: Any,
    roi_image: Any,
    *,
    geometry: ViewGeometry,
    state: ViewState,
    output_dir: Path,
    wanted: bool,
) -> dict[str, Any]:
    """原生 ROI：原坐标裁剪、无重采样；PNG 只对原生类型承诺无损。"""
    info: dict[str, Any] = {
        "wanted": wanted,
        "row1": geometry.roi_row1,
        "column1": geometry.roi_column1,
        "row2": geometry.roi_row2,
        "column2": geometry.roi_column2,
        "width": geometry.roi_width,
        "height": geometry.roi_height,
        "coordinate_space": "source",
        "row_column_order": ["row1", "column1", "row2", "column2"],
        "inclusive": True,
        "resampled": False,
        "source_dtype": state.dtype,
        "source_channels": state.channels,
        "fidelity": "exact_native_1to1",
        "origin_mapping": (
            f"native_roi[0,0] 对应的原图坐标 = (row={geometry.roi_row1}, "
            f"column={geometry.roi_column1})"
        ),
    }
    if not wanted:
        return info
    domain_area = int(ha.area_center(ha.get_domain(roi_image))[0][0])
    info["domain_area"] = domain_area
    info["is_full_domain"] = domain_area == geometry.pixel_count
    lossless = state.dtype in PNG_NATIVE_DTYPES and state.channels in PNG_NATIVE_CHANNELS
    if lossless:
        path = output_dir / "native_roi.png"
        written = _write_png(ha, roi_image, path)
        info.update(written)
        info["preview_dtype"] = state.dtype
        info["preview_channels"] = state.channels
        info["lossless"] = True
        info["display_mapping"] = None
        info["roundtrip"] = _verify_roundtrip(ha, roi_image, path)
    else:
        # 非原生（类型或通道）：不写「无损 PNG」，改为声明映射的显示图 + 原始引用。
        normalized, mapping = _display_ready(ha, roi_image)
        # 走进本支就一定需要映射声明（类型非原生，或通道不在 1/3）。
        assert mapping is not None, "非原生路径必须给出映射声明"
        path = output_dir / "native_roi_display.png"
        written = _write_png(ha, normalized, path)
        info.update(written)
        info["preview_dtype"] = str(ha.get_image_type(normalized)[0])
        info["preview_channels"] = int(ha.count_channels(normalized)[0])
        info["lossless"] = False
        info["fidelity"] = "native_roi_linear_mapped"
        info["display_mapping"] = mapping
        if state.dtype not in PNG_NATIVE_DTYPES:
            info["source_object_note"] = (
                f"原图类型 {state.dtype} 不能由 PNG 原样表达（本机实测 write_image 报 #9001）；"
                "本文件是带映射的显示图，原始像素请用 inspect_runtime(pixels) 或 object_ref 读取"
            )
        else:
            info["source_object_note"] = (
                f"原图 {state.dtype}/{state.channels}ch 不能由 HALCON PNG 原样表达"
                "（本机实测 2/4 通道 write_image 报 #9005）；"
                f"本文件保留了通道 {mapping.get('used_channels')}，"
                "未保留的通道请用 inspect_runtime(pixels) 或 object_ref 读取"
            )
    return info


def _capture_display(
    ha: Any,
    store: Any,
    roi_image: Any,
    *,
    geometry: ViewGeometry,
    state: ViewState,
    output_dir: Path,
    draw_layers: bool,
    paint_layers: Mapping[str, Any],
) -> dict[str, Any]:
    """当前视野呈现图：nearest 缩放 + 可选图层，标注保真度与映射。"""
    source_dtype = state.dtype
    # 任意 dtype/通道都要能出图：非原生（real/int4/2ch/4ch…）走声明映射，
    # 绝不把 #9001/#9005 抛给 Agent。
    scaled, mapping = _display_ready(ha, roi_image)
    if geometry.display_width == geometry.roi_width and geometry.display_height == geometry.roi_height:
        display = scaled
        interpolation = "none（显示尺寸等于 ROI，未缩放）"
    else:
        display = ha.zoom_image_size(
            scaled, geometry.display_width, geometry.display_height, "nearest_neighbor"
        )
        interpolation = "nearest_neighbor"
    layers_applied: list[dict[str, Any]] = []
    if draw_layers:
        display, layers_applied = _draw_layers(
            ha,
            store,
            display,
            state.layers,
            row1=geometry.roi_row1,
            column1=geometry.roi_column1,
            geometry=geometry,
            scale_row=geometry.scale_row,
            scale_column=geometry.scale_column,
        )
    dtype = str(ha.get_image_type(display)[0])
    channels = int(ha.count_channels(display)[0])
    path = output_dir / "display.png"
    written = _write_png(ha, display, path)
    info: dict[str, Any] = {
        "width": geometry.display_width,
        "height": geometry.display_height,
        "source_dtype": source_dtype,
        "preview_dtype": dtype,
        "preview_channels": channels,
        "fidelity": geometry.fidelity,
        "resampled": geometry.resampled,
        "interpolation": interpolation,
        "lossless_vs_source": (
            geometry.fidelity == "exact_native_1to1"
            and source_dtype in PNG_NATIVE_DTYPES
            and state.channels in PNG_NATIVE_CHANNELS
            and not layers_applied
        ),
        "display_mapping": mapping,
        "layers": layers_applied,
        "layers_included": bool(layers_applied),
        "paint_layers": dict(paint_layers),
        "note": (
            "display 不是原始数据：只有 fidelity=exact_native_1to1 且未叠加图层时与原图像素一致。"
            "整数倍放大是 nearest 复制的无新灰度值放大；缩小与非整数放大为重采样。"
            "此外 MCP 无损传输也不保证视觉模型内部没有再缩放。"
        ),
        "row_column_transform": geometry.mapping(),
        **written,
    }
    info["roundtrip"] = _verify_roundtrip(ha, display, path)
    info["display_pixel_sampling"] = {
        "rule": "source_row = roi_row1 + floor(display_row * roi_height / display_height)",
        "verified_in_tests": "T11-V3 逐像素核对（zoom ×1/×2/×4/×8 与缩小）",
    }
    if layers_applied:
        info["layer_precision_note"] = (
            "叠加只改显示副本；Region 面积与 XLD 浮点几何仍以 object_ref 为准，"
            "隐藏图层后的同一视野不残留任何画线"
        )
    return info


# ---------------------------------------------------------------------------
# 作业分发
# ---------------------------------------------------------------------------


def handle_view_job(
    ha: Any, store: Any, views: ViewStore, job: Mapping[str, Any], *, output_dir: Path
) -> dict[str, Any]:
    """``kind=view`` 的统一入口：open / update / capture / close。"""
    action = str(job.get("action") or "")
    if action == "mosaic":
        from halcon_mcp.runtime.mosaic import capture_mosaic

        return capture_mosaic(ha, store, job, output_dir=output_dir)
    if action == "open":
        return open_view(ha, store, views, job)
    if action == "update":
        return update_view(ha, store, views, job)
    if action == "capture":
        return capture_view(ha, store, views, job, output_dir=output_dir)
    if action == "close":
        view_id = str(job.get("view_id") or "")
        released = views.clear() if not view_id else []
        if view_id:
            try:
                entry = _require_view(views, job)
            except ContractError as exc:
                return _lookup_failure(exc, view_id=view_id, known_views=views.view_ids())
            # 单视图关闭：从内部表移除（LRU 顺序同步）。
            views.remove(entry.state.view_id)
            return {"ok": True, "view_id": view_id, "closed": True, "views_open": views.size()}
        return {"ok": True, "closed": released, "views_open": views.size()}
    return {
        "ok": False,
        "status": "rejected",
        "error": {
            "kind": "invalid_request",
            "message": f"未知 view action: {action!r}；可用: open/update/capture/close",
        },
    }


__all__ = [
    "MAX_INDEX_LABELS",
    "MAX_PNG_BYTES",
    "ViewEntry",
    "ViewStore",
    "capture_view",
    "handle_view_job",
    "new_view_id",
    "open_view",
    "update_view",
]
