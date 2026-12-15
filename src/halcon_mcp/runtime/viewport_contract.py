"""M11 Agent Viewport 契约层：视图状态、坐标几何、保真度分类与请求校验。

本模块是**纯逻辑**（不导入 ``halcon``），因此可以在知识 MCP 的开发虚拟环境里被
pytest 完整覆盖；真正调用 HALCON 渲染的代码在 :mod:`halcon_mcp.runtime.viewport`。

设计要点（每条都对应 T11-V* 的验收口径）：

1. **原始对象是权威**：Viewport 只保存引用与显示状态，任何 layer 都只在渲染副本
   上画线；渲染前/后都核对源文件 SHA-256 与源对象几何未变。
2. **状态只用浮点**：``center_row/center_col`` 与 ``zoom`` 是连续量，zoom/pan 只做
   算术更新，从不先栅格化再反算——这是「连续 zoom/pan 后无累计偏移」的前提。
3. **显示网格与原始网格显式分开**：
   - ``native_roi`` 是整数像素矩形（HALCON ``crop_rectangle1`` 口径），逐像素等于
     原图，可用于无损 PNG；
   - ``display`` 是当前视野的呈现图，带 ``fidelity`` 与双向坐标映射；
   - 缩小/非整数放大一律标注为重采样，绝不称为「原始无损」。
4. **HALCON nearest 采样规则已实测**：``zoom_image_size`` 输出像素 d 取自输入
   ``floor(d * in / out)``。本模块的 ``display_to_source`` 用同一规则，保证
   「display 像素 → 原始采样值」可被逐点验证（T11-V3）。
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from halcon_mcp.runtime.contract import ContractError

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

# view_id 形态：view_ + 12 位十六进制（与 run_id/job_id 风格一致，便于日志检索）。
VIEW_ID_PREFIX = "view_"

MIN_ZOOM = 1.0 / 64.0
MAX_ZOOM = 64.0
DEFAULT_ZOOM = 1.0

MIN_VIEWPORT = 16
MAX_VIEWPORT = 4096
DEFAULT_VIEWPORT_WIDTH = 800
DEFAULT_VIEWPORT_HEIGHT = 600

# 单个捕获产物（display 或 native_roi）允许的最大像素数。超出必须显式拒绝并给出
# 「怎么缩小」的提示，而不是让 Worker 吃满内存或让 MCP 传一个几百 MB 的 PNG。
MAX_CAPTURE_PIXELS = 16_000_000

# 每个 Worker 会话最多保留多少个视图（LRU）。视图只存引用与状态，不存像素。
MAX_VIEWS = 8

MODE_DISPLAY = "display"
MODE_NATIVE_ROI = "native_roi"
MODE_BOTH = "both"
VIEW_MODES = (MODE_DISPLAY, MODE_NATIVE_ROI, MODE_BOTH)

LAYER_IMAGE = "image"
LAYER_REGIONS = "regions"
LAYER_XLD = "xld"
LAYER_INDICES = "indices"
LAYER_ALPHA = "alpha"
LAYER_KEYS = (LAYER_IMAGE, LAYER_REGIONS, LAYER_XLD, LAYER_INDICES, LAYER_ALPHA)

REGION_MODE_OUTLINE = "outline"
REGION_MODE_FILL = "fill"
REGION_MODES = (REGION_MODE_OUTLINE, REGION_MODE_FILL)

# 保真度标签：Agent 必须能仅凭这些字符串判断「这张图能不能当原始像素用」。
FIDELITY_EXACT_1TO1 = "exact_native_1to1"
FIDELITY_NEAREST_INTEGER_UPSCALE = "nearest_integer_upscale"
FIDELITY_NEAREST_FRACTIONAL_UPSCALE = "nearest_resampled_upscale"
FIDELITY_NEAREST_DOWNSCALE = "nearest_resampled_downscale"
# native_roi 在原始类型无法由 PNG 原样表达时给出的标签（显示映射，不是原始数值）。
FIDELITY_NATIVE_ROI_LINEAR_MAPPED = "native_roi_linear_mapped"
FIDELITIES = (
    FIDELITY_EXACT_1TO1,
    FIDELITY_NEAREST_INTEGER_UPSCALE,
    FIDELITY_NEAREST_FRACTIONAL_UPSCALE,
    FIDELITY_NEAREST_DOWNSCALE,
    FIDELITY_NATIVE_ROI_LINEAR_MAPPED,
)

DISPLAY_MAPPING_NONE = "none"
DISPLAY_MAPPING_LINEAR_MINMAX = "linear_minmax_to_byte"

# PNG 原生可表达的类型（本机实测，见 M11-development.md §4）：
# - byte 1ch/3ch：8-bit 灰度/RGB，无损；
# - uint2 1ch/3ch：16-bit 灰度/RGB，读取链往返位深不变；
# - real/int4/int2/direction/complex：write_image 报 #9001，必须走声明映射的显示图。
PNG_NATIVE_DTYPES = ("byte", "uint2")
# HALCON write_image(..., 'png') 只接受 1 或 3 通道（M11 验收实测：2ch/4ch 报 #9005）。
# 这不是「PNG 规范」的限制，而是 HALCON 写出端的限制，因此判据必须按通道数收紧，
# 否则 2/4 通道会在落盘时抛错，整条 capture 失败。
PNG_NATIVE_CHANNELS = (1, 3)

KIND_VIEW_NOT_FOUND = "view_not_found"
KIND_VIEW_EXPIRED = "view_expired"
KIND_UNSUPPORTED_DTYPE = "unsupported_dtype"
KIND_LAYER_REQUIRED = "layer_required"
KIND_ROI_OUT_OF_RANGE = "roi_out_of_range"
KIND_CAPTURE_TOO_LARGE = "capture_too_large"

COORDINATE_TRANSFORM_NOTE = (
    "坐标一律 row/column、0 起。连续映射按像素中心约定："
    "source = roi_origin + (display + 0.5) * roi_size / display_size - 0.5，"
    "两者互为精确逆变换（浮点误差 < 1e-9）。整数采样映射严格遵循 HALCON "
    "zoom_image_size 的 nearest 规则：source = roi_origin + floor(display * roi_size / display_size)。"
)

COLOR_DEFAULTS: dict[str, tuple[int, int, int]] = {
    LAYER_REGIONS: (0, 255, 0),
    LAYER_XLD: (255, 80, 0),
    LAYER_INDICES: (255, 255, 0),
}


# ---------------------------------------------------------------------------
# 视图状态
# ---------------------------------------------------------------------------


@dataclass
class ViewState:
    """一个 view_id 的完整状态（只含元数据与引用，**不含像素**）。

    ``center_row/center_col`` 用浮点保存：``focus`` 命中的 Region 质心常常是
    ``x.5``，强行取整会让多次 zoom 后视野漂移。
    """

    view_id: str
    source_kind: str
    source_ref: str
    width: int
    height: int
    dtype: str
    channels: int
    run_id: str | None = None
    source_file: str | None = None
    source_sha256: str | None = None
    center_row: float = 0.0
    center_column: float = 0.0
    zoom: float = DEFAULT_ZOOM
    viewport_width: int = DEFAULT_VIEWPORT_WIDTH
    viewport_height: int = DEFAULT_VIEWPORT_HEIGHT
    layers: dict[str, Any] = field(default_factory=dict)
    epoch: str = ""
    created_at: float = 0.0
    updated_at: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "view_id": self.view_id,
            "source": {
                "kind": self.source_kind,
                "ref": self.source_ref,
                "run_id": self.run_id,
                "file": self.source_file,
                "sha256": self.source_sha256,
                "width": self.width,
                "height": self.height,
                "dtype": self.dtype,
                "channels": self.channels,
            },
            "center": {"row": round(self.center_row, 9), "column": round(self.center_column, 9)},
            "zoom": round(self.zoom, 9),
            "viewport": {"width": self.viewport_width, "height": self.viewport_height},
            "layers": self.layers,
            "lifetime": {"worker_epoch": self.epoch, "scope": "worker_session"},
        }


@dataclass(frozen=True)
class ViewGeometry:
    """由状态推导出的可视区域与显示网格（纯计算，可独立验证）。"""

    width: int
    height: int
    zoom: float
    viewport_width: int
    viewport_height: int
    # 连续可见矩形（像素中心约定，可能越过图像边界）
    visible_row1: float
    visible_column1: float
    visible_row2: float
    visible_column2: float
    # 整数像素 ROI（含端点），已裁剪到图像内
    roi_row1: int
    roi_column1: int
    roi_row2: int
    roi_column2: int
    display_width: int
    display_height: int
    scale_row: float
    scale_column: float
    fidelity: str
    clipped: bool
    viewport_limited: bool

    @property
    def roi_height(self) -> int:
        return self.roi_row2 - self.roi_row1 + 1

    @property
    def roi_width(self) -> int:
        return self.roi_column2 - self.roi_column1 + 1

    @property
    def resampled(self) -> bool:
        return self.fidelity != FIDELITY_EXACT_1TO1

    @property
    def pixel_count(self) -> int:
        return self.roi_width * self.roi_height

    def display_pixel_count(self) -> int:
        return self.display_width * self.display_height

    def mapping(self) -> dict[str, Any]:
        return {
            "native_roi": [self.roi_row1, self.roi_column1, self.roi_row2, self.roi_column2],
            "roi_order": ["row1", "column1", "row2", "column2"],
            "roi_inclusive": True,
            "display_size": [self.display_width, self.display_height],
            "display_scale": {
                "row": round(self.scale_row, 9),
                "column": round(self.scale_column, 9),
            },
            "display_to_source": (
                "source_row = native_roi.row1 + floor(display_row * roi_height / display_height); "
                "source_column = native_roi.column1 + floor(display_column * roi_width / display_width)"
            ),
            "source_to_display": (
                "source_row 的 display 行为 [ceil(k*display_height/roi_height), "
                "ceil((k+1)*display_height/roi_height)-1]，k = source_row - native_roi.row1；"
                "该区间为空表示缩小显示跳过了这个源像素"
            ),
            "continuous": {
                "display_to_source": (
                    "source = roi_origin + (display + 0.5) * roi_size / display_size - 0.5"
                ),
                "source_to_display": (
                    "display = (source - roi_origin + 0.5) * display_size / roi_size - 0.5"
                ),
            },
            "coordinate_note": COORDINATE_TRANSFORM_NOTE,
        }

    def as_dict(self) -> dict[str, Any]:
        return {
            "source_size": {"width": self.width, "height": self.height},
            "viewport": {"width": self.viewport_width, "height": self.viewport_height},
            "zoom": round(self.zoom, 9),
            "visible_roi": {
                "row1": round(self.visible_row1, 9),
                "column1": round(self.visible_column1, 9),
                "row2": round(self.visible_row2, 9),
                "column2": round(self.visible_column2, 9),
                "note": "连续坐标（像素中心），可能越过图像边界；越界部分没有像素",
            },
            "native_roi": {
                "row1": self.roi_row1,
                "column1": self.roi_column1,
                "row2": self.roi_row2,
                "column2": self.roi_column2,
                "width": self.roi_width,
                "height": self.roi_height,
                "clipped_to_image": self.clipped,
            },
            "display": {
                "width": self.display_width,
                "height": self.display_height,
                "scale_row": round(self.scale_row, 9),
                "scale_column": round(self.scale_column, 9),
                "fidelity": self.fidelity,
                "resampled": self.resampled,
                "viewport_limited": self.viewport_limited,
            },
            "row_column_transform": self.mapping(),
        }


# ---------------------------------------------------------------------------
# 几何推导
# ---------------------------------------------------------------------------


def _clamp_zoom(value: float) -> float:
    return max(MIN_ZOOM, min(MAX_ZOOM, float(value)))


def _round_half_up(value: float) -> int:
    """四舍五入到整数（Python 的 round 是银行家舍入，会在 .5 上抖动）。"""
    return int(math.floor(float(value) + 0.5))


def compute_geometry(
    *,
    width: int,
    height: int,
    center_row: float,
    center_column: float,
    zoom: float,
    viewport_width: int,
    viewport_height: int,
    roi_override: Sequence[int] | None = None,
    dtype: str = "byte",
) -> ViewGeometry:
    """由视图状态算可视矩形、整数 ROI、显示网格与保真度。

    ``roi_override`` 是显式 ``[row1, column1, row2, column2]``（含端点），用于
    「按原图坐标直接取某块无损 ROI」；给定时忽略视野，但 display 仍按 ``zoom``
    生成，且保真度按实际缩放判定。
    """
    if width < 1 or height < 1:
        raise ContractError(f"图像尺寸不合法: {width}x{height}")
    zoom = _clamp_zoom(zoom)
    clipped = False
    viewport_limited = False
    if roi_override is not None:
        row1, column1, row2, column2 = (int(value) for value in roi_override)
        if not (0 <= row1 <= row2 < height and 0 <= column1 <= column2 < width):
            raise ContractError(
                f"roi 超出图像范围或顺序错误: {list(roi_override)}；"
                f"要求 0 <= row1 <= row2 <= {height - 1}, 0 <= column1 <= column2 <= {width - 1}",
                kind=KIND_ROI_OUT_OF_RANGE,
            )
        roi_row1, roi_column1, roi_row2, roi_column2 = row1, column1, row2, column2
    else:
        # ROI 的像素数固定为 round(viewport / zoom)：这样 zoom=1 时恰好是
        # viewport 大小（1:1），×2/×4/×8 时显示网格正好是 viewport 的整数倍，
        # 不会因为半像素取整产生 601 行这种「多一行」的漂移。
        target_w = max(1, int(round(viewport_width / zoom)))
        target_h = max(1, int(round(viewport_height / zoom)))
        roi_column1 = _round_half_up(center_column - (target_w - 1) / 2.0)
        roi_row1 = _round_half_up(center_row - (target_h - 1) / 2.0)
        roi_column2 = roi_column1 + target_w - 1
        roi_row2 = roi_row1 + target_h - 1
        if roi_row1 < 0:
            roi_row1 = 0
            clipped = True
        if roi_column1 < 0:
            roi_column1 = 0
            clipped = True
        if roi_row2 > height - 1:
            roi_row2 = height - 1
            clipped = True
        if roi_column2 > width - 1:
            roi_column2 = width - 1
            clipped = True
        if roi_row2 < roi_row1:
            roi_row1 = roi_row2 = max(0, min(height - 1, roi_row1))
            viewport_limited = True
        if roi_column2 < roi_column1:
            roi_column1 = roi_column2 = max(0, min(width - 1, roi_column1))
            viewport_limited = True
    visible_row1 = roi_row1 - 0.5
    visible_column1 = roi_column1 - 0.5
    visible_row2 = roi_row2 + 0.5
    visible_column2 = roi_column2 + 0.5

    roi_height = roi_row2 - roi_row1 + 1
    roi_width = roi_column2 - roi_column1 + 1
    display_width = max(1, int(round(roi_width * zoom)))
    display_height = max(1, int(round(roi_height * zoom)))
    scale_row = display_height / roi_height
    scale_column = display_width / roi_width
    fidelity = classify_fidelity(
        zoom=zoom,
        scale_row=scale_row,
        scale_column=scale_column,
        clipped=clipped,
        viewport_limited=viewport_limited,
    )
    return ViewGeometry(
        width=width,
        height=height,
        zoom=zoom,
        viewport_width=viewport_width,
        viewport_height=viewport_height,
        visible_row1=visible_row1,
        visible_column1=visible_column1,
        visible_row2=visible_row2,
        visible_column2=visible_column2,
        roi_row1=roi_row1,
        roi_column1=roi_column1,
        roi_row2=roi_row2,
        roi_column2=roi_column2,
        display_width=display_width,
        display_height=display_height,
        scale_row=scale_row,
        scale_column=scale_column,
        fidelity=fidelity,
        clipped=clipped,
        viewport_limited=viewport_limited,
    )


def classify_fidelity(
    *,
    zoom: float,
    scale_row: float,
    scale_column: float,
    clipped: bool = False,
    viewport_limited: bool = False,
) -> str:
    """判定 display 的保真度标签。

    只有「1:1，且没有因为视野越界被改动」才算 ``exact_native_1to1``；缩小与
    非整数放大一律是重采样。``viewport_limited``（视野完全在图像外）意味着显示
    的是退化视野，不能称为原始视图。
    """
    if viewport_limited:
        return FIDELITY_NEAREST_DOWNSCALE if zoom < 1.0 else FIDELITY_NEAREST_FRACTIONAL_UPSCALE
    if abs(zoom - 1.0) <= 1e-9 and abs(scale_row - 1.0) <= 1e-9 and abs(scale_column - 1.0) <= 1e-9:
        return FIDELITY_EXACT_1TO1
    if zoom < 1.0 - 1e-9:
        return FIDELITY_NEAREST_DOWNSCALE
    integer = (
        abs(scale_row - round(scale_row)) <= 1e-9
        and abs(scale_column - round(scale_column)) <= 1e-9
        and round(scale_row) == round(scale_column)
        and round(scale_row) >= 2
    )
    return FIDELITY_NEAREST_INTEGER_UPSCALE if integer else FIDELITY_NEAREST_FRACTIONAL_UPSCALE


# ---------------------------------------------------------------------------
# 双向坐标映射
# ---------------------------------------------------------------------------


def display_to_source(geometry: ViewGeometry, display_row: int, display_column: int) -> tuple[int, int]:
    """display 像素 → 原始采样像素（与 HALCON nearest 规则一致）。"""
    row = geometry.roi_row1 + (int(display_row) * geometry.roi_height) // geometry.display_height
    column = geometry.roi_column1 + (
        int(display_column) * geometry.roi_width
    ) // geometry.display_width
    return row, column


def source_to_display(geometry: ViewGeometry, row: int, column: int) -> dict[str, Any]:
    """原始像素 → 显示它的 display 像素区间（``first``..``last``，含端点）。

    缩小显示时某些源像素会被跳过，此时 ``visible=False`` 且区间为空——
    这是事实披露，不是错误。
    """
    k_row = int(row) - geometry.roi_row1
    k_column = int(column) - geometry.roi_column1
    row_range = _display_span(k_row, geometry.roi_height, geometry.display_height)
    column_range = _display_span(k_column, geometry.roi_width, geometry.display_width)
    if row_range is None or column_range is None:
        return {
            "row": int(row),
            "column": int(column),
            "visible": False,
            "note": "该源像素在缩小显示中被跳过（display 没有采样它）",
        }
    first_row, last_row = row_range
    first_column, last_column = column_range
    return {
        "row": int(row),
        "column": int(column),
        "visible": True,
        "first": [first_row, first_column],
        "last": [last_row, last_column],
    }


def _display_span(k: int, roi_size: int, display_size: int) -> tuple[int, int] | None:
    """满足 ``floor(d * roi_size / display_size) == k`` 的 d 区间。"""
    if k < 0 or k >= roi_size:
        return None
    start = -(-k * display_size // roi_size)  # ceil
    stop = -(-(k + 1) * display_size // roi_size) - 1
    if stop < start:
        return None
    return max(0, start), min(display_size - 1, stop)


def display_to_source_continuous(
    geometry: ViewGeometry, display_row: float, display_column: float
) -> tuple[float, float]:
    row = (
        geometry.roi_row1
        + (float(display_row) + 0.5) * geometry.roi_height / geometry.display_height
        - 0.5
    )
    column = (
        geometry.roi_column1
        + (float(display_column) + 0.5) * geometry.roi_width / geometry.display_width
        - 0.5
    )
    return row, column


def source_to_display_continuous(
    geometry: ViewGeometry, row: float, column: float
) -> tuple[float, float]:
    display_row = (
        (float(row) - geometry.roi_row1 + 0.5) * geometry.display_height / geometry.roi_height
        - 0.5
    )
    display_column = (
        (float(column) - geometry.roi_column1 + 0.5) * geometry.display_width / geometry.roi_width
        - 0.5
    )
    return display_row, display_column


# ---------------------------------------------------------------------------
# 缩放/平移/focus 更新（纯算术，不做栅格化）
# ---------------------------------------------------------------------------


def clamp_center(
    center_row: float, center_column: float, *, width: int, height: int
) -> tuple[float, float]:
    """把中心限制在图像内（端点用像素中心 0 与 size-1）。"""
    return (
        min(max(float(center_row), 0.0), float(height - 1)),
        min(max(float(center_column), 0.0), float(width - 1)),
    )


def apply_zoom(
    center_row: float, center_column: float, zoom: float, factor: float
) -> tuple[float, float, float]:
    """以当前中心为不动点缩放：连续量直接相乘，不引入栅格化误差。"""
    if not math.isfinite(factor) or factor <= 0:
        raise ContractError(f"zoom_factor 必须是 > 0 的有限数: {factor!r}")
    return float(center_row), float(center_column), _clamp_zoom(float(zoom) * float(factor))


def apply_pan(
    center_row: float,
    center_column: float,
    zoom: float,
    pan_row: float,
    pan_column: float,
) -> tuple[float, float]:
    """平移：``pan`` 的单位是**显示像素**，按当前 zoom 换算成原图单位。"""
    zoom = _clamp_zoom(zoom)
    return float(center_row) + float(pan_row) / zoom, float(center_column) + float(pan_column) / zoom


def fit_zoom_and_center(
    *,
    box_row1: float,
    box_column1: float,
    box_row2: float,
    box_column2: float,
    viewport_width: int,
    viewport_height: int,
    padding: float = 0.1,
    inclusive: bool = True,
) -> tuple[float, float, float]:
    """``focus`` 的纯计算部分：让 bbox（含 padding）刚好铺满视野。

    ``inclusive=True``（Region 的整数 bbox）时尺寸按 ``r2-r1+1``；
    ``False``（XLD 的亚像素 bbox）按 ``r2-r1``。padding 为相对 bbox 尺寸的比例。
    """
    if not math.isfinite(padding) or padding < 0:
        raise ContractError(f"padding 必须是 >= 0 的有限数: {padding!r}")
    extra = 1.0 if inclusive else 0.0
    span_row = max(1e-9, float(box_row2) - float(box_row1) + extra)
    span_column = max(1e-9, float(box_column2) - float(box_column1) + extra)
    factor = 1.0 + 2.0 * float(padding)
    zoom_row = viewport_height / (span_row * factor)
    zoom_column = viewport_width / (span_column * factor)
    zoom = _clamp_zoom(min(zoom_row, zoom_column))
    center_row = (float(box_row1) + float(box_row2)) / 2.0
    center_column = (float(box_column1) + float(box_column2)) / 2.0
    return center_row, center_column, zoom


# ---------------------------------------------------------------------------
# layers
# ---------------------------------------------------------------------------


def default_layers() -> dict[str, Any]:
    """默认图层：只显示原图（叠加全部关闭，避免默认污染像素判断）。"""
    return {
        LAYER_IMAGE: {"enabled": True},
        LAYER_REGIONS: {
            "enabled": False,
            "region_ref": None,
            "mode": REGION_MODE_OUTLINE,
            "color": list(COLOR_DEFAULTS[LAYER_REGIONS]),
            "alpha": 1.0,
            "line_width": 2,
        },
        LAYER_XLD: {
            "enabled": False,
            "xld_ref": None,
            "color": list(COLOR_DEFAULTS[LAYER_XLD]),
            "alpha": 1.0,
            "line_width": 1,
        },
        LAYER_INDICES: {
            "enabled": False,
            "region_ref": None,
            "color": list(COLOR_DEFAULTS[LAYER_INDICES]),
            "alpha": 1.0,
            "font_size": 16,
            "offset": [0, 0],
            "format": "#{index}",
        },
        LAYER_ALPHA: {"enabled": True, "value": 1.0},
    }


def _check_color(value: Any, *, layer: str) -> tuple[int, int, int]:
    if value is None:
        return COLOR_DEFAULTS.get(layer, (255, 255, 255))
    if not isinstance(value, (list, tuple)) or len(value) not in (1, 3):
        raise ContractError(f"layers.{layer}.color 必须是 [gray] 或 [r, g, b]")
    out: list[int] = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, int) or not 0 <= item <= 255:
            raise ContractError(f"layers.{layer}.color 的每个分量必须是 0..255 的整数")
        out.append(int(item))
    if len(out) == 1:
        out = out * 3
    return out[0], out[1], out[2]


def _check_alpha(value: Any, *, layer: str) -> float:
    if value is None:
        return 1.0
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ContractError(f"layers.{layer}.alpha 必须是 0..1 的数")
    alpha = float(value)
    if not math.isfinite(alpha) or not 0.0 <= alpha <= 1.0:
        raise ContractError(f"layers.{layer}.alpha 必须在 0..1: {value!r}")
    return alpha


def merge_layers(*, base: Mapping[str, Any] | None, update: Mapping[str, Any] | None) -> dict[str, Any]:
    """在已有图层上做部分更新（只改显式给出的键）。

    未知图层名直接拒绝：静默忽略会让 Agent 以为「图层已打开」而实际没画。
    """
    merged = _copy_layers(base) if base else default_layers()
    if not update:
        return merged
    if not isinstance(update, Mapping):
        raise ContractError("layers 必须是对象")
    unknown = [str(key) for key in update if key not in LAYER_KEYS]
    if unknown:
        raise ContractError(
            f"未知图层: {unknown}；可用图层: {list(LAYER_KEYS)}"
        )
    for name in LAYER_KEYS:
        if name not in update:
            continue
        patch = update[name]
        if name == LAYER_IMAGE:
            if isinstance(patch, Mapping):
                merged[LAYER_IMAGE]["enabled"] = bool(patch.get("enabled", True))
            else:
                merged[LAYER_IMAGE]["enabled"] = bool(patch)
            continue
        if not isinstance(patch, Mapping):
            raise ContractError(f"layers.{name} 必须是对象（含 enabled/color/alpha 等字段）")
        target = merged[name]
        if "enabled" in patch:
            target["enabled"] = bool(patch["enabled"])
        if name == LAYER_ALPHA:
            if "value" in patch:
                target["value"] = _check_alpha(patch["value"], layer=name)
            continue
        if "color" in patch:
            target["color"] = list(_check_color(patch["color"], layer=name))
        if "alpha" in patch:
            target["alpha"] = _check_alpha(patch["alpha"], layer=name)
        if name == LAYER_REGIONS:
            if "mode" in patch:
                mode = str(patch["mode"])
                if mode not in REGION_MODES:
                    raise ContractError(f"layers.regions.mode 必须是 {'/'.join(REGION_MODES)}")
                target["mode"] = mode
            if "region_ref" in patch:
                target["region_ref"] = _optional_name(patch["region_ref"], "layers.regions.region_ref")
            if "line_width" in patch:
                target["line_width"] = _check_positive_int(
                    patch["line_width"], "layers.regions.line_width", maximum=32
                )
        elif name == LAYER_XLD:
            if "xld_ref" in patch:
                target["xld_ref"] = _optional_name(patch["xld_ref"], "layers.xld.xld_ref")
            if "line_width" in patch:
                target["line_width"] = _check_positive_int(
                    patch["line_width"], "layers.xld.line_width", maximum=32
                )
        elif name == LAYER_INDICES:
            if "region_ref" in patch:
                target["region_ref"] = _optional_name(
                    patch["region_ref"], "layers.indices.region_ref"
                )
            if "font_size" in patch:
                target["font_size"] = _check_positive_int(
                    patch["font_size"], "layers.indices.font_size", maximum=72
                )
            if "offset" in patch:
                offset = patch["offset"]
                if not isinstance(offset, (list, tuple)) or len(offset) != 2:
                    raise ContractError("layers.indices.offset 必须是 [row, column]")
                target["offset"] = [
                    _check_int(offset[0], "layers.indices.offset[0]"),
                    _check_int(offset[1], "layers.indices.offset[1]"),
                ]
            if "format" in patch:
                fmt = str(patch["format"])
                if "{index}" not in fmt:
                    raise ContractError("layers.indices.format 必须包含 {index} 占位符")
                target["format"] = fmt
    return merged


def _copy_layers(layers: Mapping[str, Any]) -> dict[str, Any]:
    defaults = default_layers()
    out: dict[str, Any] = {}
    for name in LAYER_KEYS:
        merged = dict(defaults[name])
        merged.update(dict(layers.get(name) or {}))
        out[name] = merged
    return out


def _optional_name(value: Any, label: str) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if ":" not in text and not text.replace("_", "").isalnum():
        raise ContractError(f"{label} 非法: {value!r}")
    return text


def _check_int(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ContractError(f"{label} 必须是整数")
    return int(value)


def _check_positive_int(value: Any, label: str, *, maximum: int) -> int:
    number = _check_int(value, label)
    if not 1 <= number <= maximum:
        raise ContractError(f"{label} 必须在 1..{maximum}")
    return number


def enabled_layers(layers: Mapping[str, Any]) -> dict[str, bool]:
    return {
        name: bool((layers.get(name) or {}).get("enabled", False)) for name in LAYER_KEYS
    }


# 每个叠加图层必需的引用字段（缺了就无法知道画什么）。
LAYER_REQUIRED_REFS: dict[str, str] = {
    LAYER_REGIONS: "region_ref",
    LAYER_XLD: "xld_ref",
    LAYER_INDICES: "region_ref",
}


def validate_layers(layers: Mapping[str, Any]) -> None:
    """校验「已启用但缺引用」的图层，供**提交前**调用（先验证后提交）。

    渲染器 ``_draw_layers`` 里也有同样的检查，但那里已经太晚：若调用方先写回
    ``ViewState`` 再渲染，一次参数错误就会把视图永久卡在非法图层上（M11 复验
    §5.1）。把判断抽到这里，提交前先跑一遍，失败请求就不会污染既有状态。
    """
    enabled = enabled_layers(layers)
    for name, required_field in LAYER_REQUIRED_REFS.items():
        if not enabled.get(name):
            continue
        if (layers.get(name) or {}).get(required_field):
            continue
        raise ContractError(
            f"{name} 图层已开启但没有 {required_field}：无法确定要叠加什么。"
            f"请给 layers.{name}.{required_field}，或把 layers.{name}.enabled 置为 false",
            kind=KIND_LAYER_REQUIRED,
        )


# ---------------------------------------------------------------------------
# 请求对象
# ---------------------------------------------------------------------------


def _check_viewport(width: Any, height: Any) -> tuple[int, int]:
    w = _check_int(width, "viewport_width")
    h = _check_int(height, "viewport_height")
    if not MIN_VIEWPORT <= w <= MAX_VIEWPORT or not MIN_VIEWPORT <= h <= MAX_VIEWPORT:
        raise ContractError(
            f"viewport 尺寸必须在 {MIN_VIEWPORT}..{MAX_VIEWPORT}: {w}x{h}"
        )
    return w, h


def _check_zoom(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ContractError(f"zoom 必须是数: {value!r}")
    zoom = float(value)
    if not math.isfinite(zoom) or zoom <= 0:
        raise ContractError(f"zoom 必须 > 0: {value!r}")
    if not MIN_ZOOM <= zoom <= MAX_ZOOM:
        raise ContractError(
            f"zoom 必须在 {MIN_ZOOM}..{MAX_ZOOM}: {value!r}"
            "（超出范围请改用多次 update_view 逐步缩放）"
        )
    return zoom


@dataclass(frozen=True)
class OpenViewRequest:
    """``open_view``：绑定图像源并建立视图。

    ``image_path`` 与 ``image_ref`` 二选一：路径用于本机图像文件，``image_ref``
    指向 ``run_hdevelop`` 捕获过的 Image 对象（只读引用，不复制像素）。
    """

    image_path: str | None = None
    image_ref: str | None = None
    run_id: str | None = None
    viewport_width: int = DEFAULT_VIEWPORT_WIDTH
    viewport_height: int = DEFAULT_VIEWPORT_HEIGHT
    zoom: float = DEFAULT_ZOOM
    center_row: float | None = None
    center_column: float | None = None
    layers: Mapping[str, Any] | None = None
    timeout_seconds: float = 60.0

    def __post_init__(self) -> None:
        has_path = bool((self.image_path or "").strip())
        has_ref = bool((self.image_ref or "").strip())
        if has_path == has_ref:
            raise ContractError("image_path 与 image_ref 必须二选一")
        w, h = _check_viewport(self.viewport_width, self.viewport_height)
        object.__setattr__(self, "viewport_width", w)
        object.__setattr__(self, "viewport_height", h)
        object.__setattr__(self, "zoom", _check_zoom(self.zoom))
        for label, value in (("center_row", self.center_row), ("center_column", self.center_column)):
            if value is None:
                continue
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ContractError(f"{label} 必须是数: {value!r}")
            if not math.isfinite(float(value)):
                raise ContractError(f"{label} 必须是有限数: {value!r}")


@dataclass(frozen=True)
class UpdateViewRequest:
    """``update_view``：只更新给出的字段（center / pan / zoom_factor / focus / layers）。"""

    view_id: str
    center_row: float | None = None
    center_column: float | None = None
    pan_row: float | None = None
    pan_column: float | None = None
    zoom: float | None = None
    zoom_factor: float | None = None
    focus_object_ref: str | None = None
    focus_index: int | None = None
    focus_padding: float = 0.1
    viewport_width: int | None = None
    viewport_height: int | None = None
    layers: Mapping[str, Any] | None = None
    timeout_seconds: float = 60.0

    def __post_init__(self) -> None:
        object.__setattr__(self, "view_id", _check_view_id(self.view_id))
        if (self.center_row is None) != (self.center_column is None):
            raise ContractError("center_row 与 center_column 必须同时给出")
        if (self.pan_row is None) != (self.pan_column is None):
            raise ContractError("pan_row 与 pan_column 必须同时给出")
        if self.zoom is not None:
            object.__setattr__(self, "zoom", _check_zoom(self.zoom))
        if self.zoom_factor is not None:
            factor = float(self.zoom_factor)
            if not math.isfinite(factor) or factor <= 0:
                raise ContractError(f"zoom_factor 必须 > 0: {self.zoom_factor!r}")
            object.__setattr__(self, "zoom_factor", factor)
        if self.zoom is not None and self.zoom_factor is not None:
            raise ContractError("zoom 与 zoom_factor 只能给一个（绝对倍率 / 相对倍率）")
        if self.focus_object_ref is not None:
            if self.center_row is not None or self.pan_row is not None:
                raise ContractError("focus 与 center/pan 不能同时给出（视野来源必须唯一）")
            if self.zoom is not None or self.zoom_factor is not None:
                raise ContractError(
                    "focus 自己决定 zoom（让 bbox 铺满视野），不能再叠加 zoom/zoom_factor；"
                    "需要更紧的视野请调大 focus_padding 或 focus 后再单独 update_view"
                )
            if self.focus_index is not None and self.focus_index < 1:
                raise ContractError("focus_index 必须是 >= 1 的整数（HALCON 索引从 1 起）")
            padding = float(self.focus_padding)
            if not math.isfinite(padding) or padding < 0:
                raise ContractError(f"focus_padding 必须 >= 0: {self.focus_padding!r}")
        elif self.focus_index is not None:
            raise ContractError("focus_index 只在给出 focus_object_ref 时有效")
        for label, value in (
            ("viewport_width", self.viewport_width),
            ("viewport_height", self.viewport_height),
        ):
            if value is not None:
                _check_positive_int(value, label, maximum=MAX_VIEWPORT)
        if self.viewport_width is not None and self.viewport_width < MIN_VIEWPORT:
            raise ContractError(f"viewport_width 必须 >= {MIN_VIEWPORT}")

    def viewport_pair(self) -> tuple[int, int] | None:
        if self.viewport_width is None and self.viewport_height is None:
            return None
        return (
            self.viewport_width or DEFAULT_VIEWPORT_WIDTH,
            self.viewport_height or DEFAULT_VIEWPORT_HEIGHT,
        )


@dataclass(frozen=True)
class CaptureViewRequest:
    """``capture_view``：输出当前视野（display）与/或原尺寸 ROI。"""

    view_id: str
    mode: str = MODE_DISPLAY
    roi: Sequence[int] | None = None
    include_layers: bool = True
    layers: Mapping[str, Any] | None = None
    max_pixels: int = MAX_CAPTURE_PIXELS
    timeout_seconds: float = 60.0

    def __post_init__(self) -> None:
        object.__setattr__(self, "view_id", _check_view_id(self.view_id))
        if self.mode not in VIEW_MODES:
            raise ContractError(f"mode 必须是 {'/'.join(VIEW_MODES)}: {self.mode!r}")
        if self.roi is not None:
            if len(self.roi) != 4:
                raise ContractError("roi 必须是 [row1, column1, row2, column2]")
            object.__setattr__(self, "roi", [int(value) for value in self.roi])
        if isinstance(self.max_pixels, bool) or not isinstance(self.max_pixels, int):
            raise ContractError("max_pixels 必须是整数")
        if not 1 <= self.max_pixels <= 400_000_000:
            raise ContractError("max_pixels 必须在 1..400000000")

    @property
    def wants_display(self) -> bool:
        return self.mode in (MODE_DISPLAY, MODE_BOTH)

    @property
    def wants_native_roi(self) -> bool:
        return self.mode in (MODE_NATIVE_ROI, MODE_BOTH)


def _check_view_id(value: Any) -> str:
    text = str(value or "").strip()
    if not text.startswith(VIEW_ID_PREFIX) or not text[len(VIEW_ID_PREFIX) :].isalnum():
        raise ContractError(f"view_id 形式应为 {VIEW_ID_PREFIX}<hex>: {value!r}")
    return text


# ---------------------------------------------------------------------------
# 显示映射（非 PNG 原生类型）
# ---------------------------------------------------------------------------


def linear_display_mapping(
    *, source_min: float, source_max: float, dtype: str, channels: int = 1
) -> dict[str, Any]:
    """real/int4 等无法直接写 PNG 时的显示映射声明（绝不静默归一）。

    ``channels`` 只用于在声明里写清「这是几通道的显示图」，不改变映射公式：
    每个通道各自按同一 min/max 线性映射到 byte。
    """
    span = float(source_max) - float(source_min)
    scale = 255.0 / span if span > 0 else 1.0
    return {
        "kind": DISPLAY_MAPPING_LINEAR_MINMAX,
        "source_dtype": dtype,
        "source_channels": int(channels),
        "source_min": source_min,
        "source_max": source_max,
        "scale": scale,
        "offset": -float(source_min) * scale,
        "target": "byte[0,255]",
        "formula": "display = clip(round((source - source_min) * scale), 0, 255)",
        "lossless": False,
        "note": (
            "该映射是预览显示路径的有损 byte 映射，不表示 PNG 无法保存源类型；"
            "uint2 源图本身可由 PNG 无损保存，而窗口渲染与叠加后的预览以 byte 表达。"
            "原始数值请用 object_ref + inspect_runtime"
        ),
    }


def channel_display_mapping(*, source_channels: int, used_channels: Sequence[int]) -> dict[str, Any]:
    """多通道（2/4）无法直接写 PNG 时的通道映射声明。

    HALCON ``write_image(..., 'png')`` 只接受 1 或 3 通道（2/4 通道实测 ``#9005``），
    因此必须降通道。取舍是明确的、不猜语义：

    - 2 通道：取**第 1 通道**灰度显示，并声明丢弃第 2 通道；
    - 4 通道：取**前 3 通道**按 RGB 显示（与 ``_normalized_display`` 一致），
      声明丢弃第 4 通道。

    两种都显式写 ``channel_truncated=true`` 与 ``used_channels``，绝不假装原样。
    """
    return {
        "kind": "channel_reduced_to_png",
        "source_channels": int(source_channels),
        "preview_channels": 3 if int(source_channels) >= 3 else 1,
        "used_channels": [int(index) for index in used_channels],
        "channel_truncated": True,
        "lossless": False,
        "note": (
            "HALCON write_image(...,'png') 只接受 1 或 3 通道（本机实测 2/4 通道报 #9005）；"
            "这里按声明保留部分通道生成显示图，未保留的通道请用 object_ref + inspect_runtime 读取"
        ),
    }


def summarize_capture_paths(payload: Mapping[str, Any]) -> str:
    """给 CLI 的一行摘要（不参与 MCP 协议）。"""
    parts: list[str] = []
    display = payload.get("display")
    if isinstance(display, Mapping):
        parts.append(f"display={display.get('width')}x{display.get('height')}")
    roi = payload.get("native_roi")
    if isinstance(roi, Mapping):
        parts.append(f"roi={roi.get('width')}x{roi.get('height')}")
    return " ".join(parts) if parts else "no-image"


def iter_layer_refs(layers: Mapping[str, Any]) -> Iterable[tuple[str, str]]:
    """遍历图层里引用的对象名（用于存在性校验与证据记录）。"""
    for name in (LAYER_REGIONS, LAYER_INDICES):
        ref = (layers.get(name) or {}).get("region_ref")
        if ref:
            yield name, str(ref)
    ref = (layers.get(LAYER_XLD) or {}).get("xld_ref")
    if ref:
        yield LAYER_XLD, str(ref)


__all__ = [
    "COLOR_DEFAULTS",
    "COORDINATE_TRANSFORM_NOTE",
    "CaptureViewRequest",
    "DEFAULT_VIEWPORT_HEIGHT",
    "DEFAULT_VIEWPORT_WIDTH",
    "DEFAULT_ZOOM",
    "DISPLAY_MAPPING_LINEAR_MINMAX",
    "DISPLAY_MAPPING_NONE",
    "FIDELITIES",
    "FIDELITY_EXACT_1TO1",
    "FIDELITY_NEAREST_DOWNSCALE",
    "FIDELITY_NEAREST_FRACTIONAL_UPSCALE",
    "FIDELITY_NEAREST_INTEGER_UPSCALE",
    "KIND_CAPTURE_TOO_LARGE",
    "KIND_LAYER_REQUIRED",
    "KIND_ROI_OUT_OF_RANGE",
    "KIND_UNSUPPORTED_DTYPE",
    "KIND_VIEW_EXPIRED",
    "KIND_VIEW_NOT_FOUND",
    "LAYER_ALPHA",
    "LAYER_IMAGE",
    "LAYER_INDICES",
    "LAYER_KEYS",
    "LAYER_REGIONS",
    "LAYER_XLD",
    "MAX_CAPTURE_PIXELS",
    "MAX_VIEWPORT",
    "MAX_VIEWS",
    "MAX_ZOOM",
    "MIN_VIEWPORT",
    "MIN_ZOOM",
    "MODE_BOTH",
    "MODE_DISPLAY",
    "MODE_NATIVE_ROI",
    "OpenViewRequest",
    "PNG_NATIVE_CHANNELS",
    "PNG_NATIVE_DTYPES",
    "REGION_MODES",
    "REGION_MODE_FILL",
    "REGION_MODE_OUTLINE",
    "UpdateViewRequest",
    "VIEW_MODES",
    "VIEW_ID_PREFIX",
    "ViewGeometry",
    "ViewState",
    "apply_pan",
    "apply_zoom",
    "clamp_center",
    "channel_display_mapping",
    "classify_fidelity",
    "compute_geometry",
    "default_layers",
    "display_to_source",
    "display_to_source_continuous",
    "enabled_layers",
    "LAYER_REQUIRED_REFS",
    "validate_layers",
    "fit_zoom_and_center",
    "iter_layer_refs",
    "linear_display_mapping",
    "merge_layers",
    "source_to_display",
    "source_to_display_continuous",
    "summarize_capture_paths",
]
