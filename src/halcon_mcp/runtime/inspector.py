"""M10 Inspector：HTuple / Image / Region / XLD 的统一检查与 Region×Image 灰度统计。

本模块是 **Worker 侧**实现（真正调用 HALCON 算子），因此只在装了 ``halcon``
绑定的 Runtime 解释器里被导入；纯逻辑（请求校验、预算裁剪、引用解析）在
:mod:`halcon_mcp.runtime.contract`，可以在没有绑定的开发环境里被 pytest 覆盖。

设计约束（全部有实测基线 24.11.1.0 依据，见 ``M10-development.md``）：

1. **原始对象是权威**：Worker 保存 HObject/HTuple 的**引用**，不复制像素；
   返回给 Agent 的只有摘要与所请求的分页。
2. **``intensity``/``min_max_gray``/``gray_histo``/``entropy_gray`` 都忽略图像
   已有 Domain**（HALCON 官方 Notes 明确写了）。因此 ``domain_policy=intersection``
   必须由本模块显式做 ``intersection(Region, get_domain(Image))``，
   否则会把 Domain 外的像素算进去。
3. **``intensity`` 的 Deviation 是总体标准差（除以 N）**：本机实测
   1646 像素区域 ``Deviation²`` 与独立 Python 计算的总体方差差 2.5e-13；
   样本标准差会差 0.0012。N=1 时 HALCON 规定 Deviation=0.0。
4. **``gray_histo`` 对 real/uint2/int2/int4 会量化到 256 档**（官方 Notes），
   必须标注为量化直方图，不能冒充原始像素分布。
5. **``entropy_gray`` 只支持 byte 等少数类型**：uint2/real 报 ``#9001``，
   要按对象给出结构化错误，不能整批失败。
6. **新生成的 Region 会被 HALCON 裁剪到当前图像尺寸**（实测：未读图像前
   生成 290..400 的矩形得到空区域）。因此 ``region_only`` 的像素数也是裁剪后的。
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from halcon_mcp.runtime.contract import (
    ALLOWED_METRICS,
    DEFAULT_METRICS,
    DETAIL_ITEMS,
    DETAIL_SUMMARY,
    DOMAIN_INTERSECTION,
    IMAGE_METRICS,
    KIND_CHANNEL_REQUIRED,
    KIND_INVALID_CHANNEL,
    KIND_OBJECT_EXPIRED,
    KIND_OBJECT_INDEX_OUT_OF_RANGE,
    KIND_OBJECT_NOT_FOUND,
    KIND_PIXEL_OUT_OF_RANGE,
    KIND_TYPE_MISMATCH,
    METRIC_AREA,
    METRIC_BBOX,
    METRIC_CENTER,
    METRIC_CHANNELS,
    METRIC_CIRCULARITY,
    METRIC_CONTOURS,
    METRIC_DOMAIN,
    METRIC_ITEMS,
    METRIC_LENGTH,
    METRIC_PIXELS,
    METRIC_POINTS,
    METRIC_SIZE,
    METRIC_TYPE,
    OBJECT_TYPE_IMAGE,
    OBJECT_TYPE_OTHER,
    OBJECT_TYPE_REGION,
    OBJECT_TYPE_TUPLE,
    OBJECT_TYPE_XLD,
    POINT_SET_RESUME_NOTE,
    POINT_SET_TRUNCATED_NOTE,
    REGION_METRICS,
    REGION_STAT_METRICS,
    RESUME_OFFSET,
    RESUME_POINT_OFFSET,
    RESUME_UNSUPPORTED,
    STAT_ENTROPY,
    STAT_HISTOGRAM,
    STAT_MAX,
    STAT_MEAN,
    STAT_MIN,
    STAT_PERCENTILES,
    STAT_RANGE,
    STAT_STDDEV,
    STAT_VALID_PIXEL_COUNT,
    STAT_VARIANCE,
    TUPLE_METRICS,
    VARIANCE_NOTE,
    XLD_METRICS,
    ContractError,
    encode_scalar,
    normalize_metrics,
    stat_metric_sources,
    summarize_values,
)

# 每个 Worker 会话最多保留多少个 run 的对象引用（超出按 LRU 逐出并标记 evicted）。
MAX_STORED_RUNS = 4
# 每个 run 最多保留多少个 iconic 对象（防止巨型程序把引用表撑爆）。
MAX_CAPTURE_OBJECTS = 24
# 每个 Tuple 最多保留多少元素用于后续检索（超出如实标注 truncated）。
MAX_STORED_TUPLE = 200_000
# 单条 XLD 最多返回多少点（超出标注 truncated，不静默丢点）。
MAX_CONTOUR_POINTS = 20_000
# 记住多少个已失效的 run_id（用于把 reason 说清楚，而不是一句 not found）。
MAX_EXPIRED_HISTORY = 32

_XLD_CLASS_PREFIX = "xld"
_IMAGE_CLASS = "image"
_REGION_CLASS = "region"


# ---------------------------------------------------------------------------
# 对象存储与生命周期
# ---------------------------------------------------------------------------


@dataclass
class StoredObject:
    """一个 iconic 变量的引用 + 元数据（**不复制像素/坐标**）。"""

    name: str
    object_type: str
    value: Any
    count: int
    classes: tuple[str, ...]

    def meta(self) -> dict[str, Any]:
        return {
            "object_type": self.object_type,
            "count": self.count,
            "classes": list(self.classes),
        }


@dataclass
class StoredTuple:
    """一个控制变量（HTuple）的完整值（受 ``MAX_STORED_TUPLE`` 限制）。"""

    name: str
    values: list[Any]
    original_length: int
    element_types: tuple[str, ...]

    @property
    def truncated(self) -> bool:
        return len(self.values) < self.original_length

    def meta(self) -> dict[str, Any]:
        return {
            "object_type": OBJECT_TYPE_TUPLE,
            "length": self.original_length,
            "stored_length": len(self.values),
            "element_types": list(self.element_types),
            "truncated": self.truncated,
        }


@dataclass
class StoredRun:
    """一个 run 在当前 Worker 进程里的全部引用。"""

    run_id: str
    epoch: str
    objects: dict[str, StoredObject] = field(default_factory=dict)
    tuples: dict[str, StoredTuple] = field(default_factory=dict)
    captured_at: float = field(default_factory=time.time)
    capture_errors: dict[str, str] = field(default_factory=dict)
    truncated_names: list[str] = field(default_factory=list)

    def has(self, name: str) -> bool:
        return name in self.objects or name in self.tuples

    def describe(self) -> dict[str, Any]:
        """``run.json`` 里保存的对象清单（**不含**引用本身，重启后不可用）。"""
        payload: dict[str, Any] = {}
        for name, iconic in self.objects.items():
            payload[name] = iconic.meta()
        for name, control in self.tuples.items():
            payload[name] = control.meta()
        return payload


class ObjectStore:
    """按 run 保存引用的 LRU 存储，带明确的失效原因。

    生命周期规则（T10-4）：

    - 引用只在**创建它的 Worker 进程**里有效；Worker 被杀/重启后旧 run 的引用
      全部失效，原因 ``worker_restarted``（由 controller 比对 epoch 判定）。
    - 被 LRU 逐出的 run 记 ``evicted``，被显式释放的记 ``released``。
    - 只记录最近 ``MAX_EXPIRED_HISTORY`` 个失效 run，避免无界增长。
    """

    def __init__(self, max_runs: int = MAX_STORED_RUNS, epoch: str = "") -> None:
        self.max_runs = max(1, max_runs)
        self.epoch = epoch
        self._runs: dict[str, StoredRun] = {}
        self._order: list[str] = []
        self._expired: dict[str, str] = {}

    # -- 写入 --------------------------------------------------------------

    def put(self, stored: StoredRun) -> list[str]:
        """保存一个 run 的引用，返回被逐出的 run_id 列表。"""
        stored.epoch = self.epoch
        self._runs[stored.run_id] = stored
        if stored.run_id in self._order:
            self._order.remove(stored.run_id)
        self._order.append(stored.run_id)
        evicted: list[str] = []
        while len(self._order) > self.max_runs:
            oldest = self._order.pop(0)
            self._runs.pop(oldest, None)
            self._remember_expired(oldest, "evicted")
            evicted.append(oldest)
        return evicted

    def get(self, run_id: str) -> StoredRun | None:
        run = self._runs.get(run_id)
        if run is None:
            return None
        if run_id in self._order:
            self._order.remove(run_id)
            self._order.append(run_id)
        return run

    def release(self, run_id: str) -> bool:
        """释放单个 run 的引用；返回是否真的存在。"""
        existed = self._runs.pop(run_id, None) is not None
        if run_id in self._order:
            self._order.remove(run_id)
        if existed:
            self._remember_expired(run_id, "released")
        return existed

    def release_all(self) -> list[str]:
        released = list(self._runs)
        for run_id in released:
            self.release(run_id)
        return released

    # -- 查询 --------------------------------------------------------------

    def expired_reason(self, run_id: str) -> str | None:
        return self._expired.get(run_id)

    def run_ids(self) -> list[str]:
        """当前仍持有引用的 run（按最近使用排序）。"""
        return list(self._order)

    def size(self) -> int:
        return len(self._runs)

    def object_count(self) -> int:
        return sum(len(run.objects) + len(run.tuples) for run in self._runs.values())

    def _remember_expired(self, run_id: str, reason: str) -> None:
        self._expired[run_id] = reason
        while len(self._expired) > MAX_EXPIRED_HISTORY:
            oldest = next(iter(self._expired))
            self._expired.pop(oldest, None)


# ---------------------------------------------------------------------------
# 捕获：执行成功后读取 iconic / 控制变量
# ---------------------------------------------------------------------------


def classify_iconic(ha: Any, obj: Any) -> tuple[str, int, tuple[str, ...]]:
    """按 HALCON 对象类判定 object_type，并给出对象个数。"""
    classes = tuple(sorted({str(item) for item in (ha.get_obj_class(obj) or [])}))
    try:
        count = int(ha.count_obj(obj))
    except Exception:
        count = 1
    if classes and all(item == _IMAGE_CLASS for item in classes):
        object_type = OBJECT_TYPE_IMAGE
    elif classes and all(item.startswith(_XLD_CLASS_PREFIX) for item in classes):
        object_type = OBJECT_TYPE_XLD
    elif classes and all(item == _REGION_CLASS for item in classes):
        object_type = OBJECT_TYPE_REGION
    else:
        object_type = OBJECT_TYPE_OTHER
    return object_type, count, classes


def capture_run(
    ha: Any,
    store: ObjectStore,
    *,
    run_id: str,
    iconic_getter: Callable[[str], Any] | None,
    iconic_names: Iterable[str],
    control_values: Mapping[str, Any],
    preset_objects: Mapping[str, Any] | None = None,
) -> StoredRun:
    """把一次成功执行的引用放进 store（失败路径**绝不调用**）。

    ``iconic_getter`` 为 ``None`` 时只保存控制变量（例如 ``.hdev`` 的执行路径仍
    可提供控制 Tuple，但保留 iconic 需要读取——只有执行成功后才允许读）。
    ``preset_objects`` 是调用方已持有的对象（Procedure 的**输入**图标参数）：
    它们不能按输出参数名读取，但同样属于本次执行的原始数据。
    """
    stored = StoredRun(run_id=run_id, epoch=store.epoch)
    names = list(dict.fromkeys(str(name) for name in iconic_names))
    preset = dict(preset_objects or {})
    if len(names) > MAX_CAPTURE_OBJECTS:
        stored.truncated_names = names[MAX_CAPTURE_OBJECTS:]
        names = names[:MAX_CAPTURE_OBJECTS]
    for name in names:
        obj: Any = preset.get(name)
        if obj is None:
            if iconic_getter is None:
                stored.capture_errors[name] = "该对象不是可读取的输出图标参数"
                continue
            try:
                obj = iconic_getter(name)
            except Exception as exc:  # 变量不存在/类型不符：如实记录，不崩溃
                stored.capture_errors[name] = f"{type(exc).__name__}: {str(exc)[:160]}"
                continue
        object_type, count, classes = classify_iconic(ha, obj)
        stored.objects[name] = StoredObject(
            name=name,
            object_type=object_type,
            value=obj,
            count=count,
            classes=classes,
        )
    for name, raw in control_values.items():
        values = list(raw) if isinstance(raw, (list, tuple)) else [raw]
        stored.tuples[name] = StoredTuple(
            name=name,
            values=values[:MAX_STORED_TUPLE],
            original_length=len(values),
            element_types=tuple(sorted({type(item).__name__ for item in values})),
        )
    store.put(stored)
    return stored


def read_captured_variables(store: ObjectStore, job: Mapping[str, Any]) -> dict[str, Any]:
    """只读取本次 Worker 捕获的完整 Tuple，绝不重新调用脚本。"""
    from halcon_mcp.runtime.contract import add_variable_resume, describe_value

    run_id = str(job["run_id"])
    expected_epoch = job.get("expected_epoch")
    stored = store.get(run_id)
    reason = None
    if not expected_epoch or expected_epoch != store.epoch:
        reason = "worker_restarted"
    elif stored is None:
        reason = store.expired_reason(run_id) or "not_captured"
    variables: dict[str, Any] = {}
    for name in job["names"]:
        control = stored.tuples.get(name) if stored is not None and not reason else None
        if control is None or control.truncated:
            variables[name] = {
                "available_from_record": False,
                "error": {"kind": "run_expired", "message": "完整元组已不可用；未重新执行脚本。"},
                "reason": reason or "capture_skipped",
            }
            continue
        entry = describe_value(
            control.values, limit=job["limit"], offset=job["offset"], mode=job["mode"]
        )
        entry["offset"] = job["offset"]
        entry.update(source="runtime_capture", available_from_record=False)
        add_variable_resume(entry, run_id, name, requires_live_worker=True)
        variables[name] = entry
    expired = any("error" in entry for entry in variables.values())
    result: dict[str, Any] = {"ok": not expired, "run_id": run_id, "variables": variables}
    if expired:
        result.update(
            available_from_record=False,
            error={"kind": "run_expired", "message": "运行捕获已过期或未保留；未重新执行脚本。"},
            reason=reason or "capture_skipped",
        )
    return result


# ---------------------------------------------------------------------------
# 指标校验
# ---------------------------------------------------------------------------


def _allowed_for(object_type: str) -> tuple[str, ...]:
    return ALLOWED_METRICS.get(object_type, ())


def _split_metrics(
    object_type: str, requested: Sequence[str]
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    allowed = _allowed_for(object_type)
    usable = tuple(name for name in requested if name in allowed)
    unsupported = tuple(name for name in requested if name not in allowed)
    return usable, unsupported


def _effective_metrics(object_type: str, requested: Sequence[str]) -> tuple[str, ...]:
    if requested:
        return normalize_metrics(requested)
    return DEFAULT_METRICS.get(object_type, ())


def _error(kind: str, message: str, **extra: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {"kind": kind, "message": message}
    payload.update(extra)
    return payload


def _page_indices(total: int, offset: int, limit: int) -> list[int]:
    start = min(offset, total)
    return list(range(start + 1, min(total, start + limit) + 1))


# ---------------------------------------------------------------------------
# 预算
# ---------------------------------------------------------------------------


class _Deadline:
    """时间预算：昂贵指标逐个检查，超时就明确停下并标注，不静默半成品。"""

    def __init__(self, budget_ms: float) -> None:
        self.budget_ms = float(budget_ms)
        self.started = time.perf_counter()
        self.exceeded = False

    def remaining_ms(self) -> float:
        return self.budget_ms - (time.perf_counter() - self.started) * 1000.0

    def check(self) -> bool:
        if self.exceeded:
            return False
        if self.remaining_ms() <= 0:
            self.exceeded = True
            return False
        return True

    def as_dict(self) -> dict[str, Any]:
        return {
            "budget_ms": self.budget_ms,
            "elapsed_ms": round((time.perf_counter() - self.started) * 1000.0, 2),
            "time_exceeded": self.exceeded,
        }


def _encode_numbers(values: Iterable[Any]) -> list[Any]:
    return [encode_scalar(value) for value in values]


# ---------------------------------------------------------------------------
# 对象检查：Tuple / Image / Region / XLD
# ---------------------------------------------------------------------------


def _inspect_tuple(
    item: StoredTuple, *, metrics: Sequence[str], detail: str, limit: int, offset: int
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "object_type": OBJECT_TYPE_TUPLE,
        "length": item.original_length,
        "element_types": list(item.element_types),
        "contains_float": any(isinstance(value, float) for value in item.values),
        "stored_length": len(item.values),
        "store_truncated": item.truncated,
    }
    if item.truncated:
        payload["note"] = (
            f"该 Tuple 共 {item.original_length} 个元素，Worker 只保留了前 "
            f"{len(item.values)} 个；超出部分无法事后检索（重新运行并缩小输出）"
        )
    values = item.values
    if METRIC_ITEMS in metrics:
        mode = "items" if detail == DETAIL_ITEMS else "summary"
        payload["items"] = summarize_values(
            values, limit=limit, offset=offset, mode=mode
        )
        if mode == DETAIL_SUMMARY:
            payload["items"]["note"] = (
                "detail=summary：只返回首段采样；需要翻页请用 detail=items + offset/limit"
            )
    elif detail == DETAIL_ITEMS:
        payload["items"] = summarize_values(
            values, limit=limit, offset=offset, mode="items"
        )
    payload["allowed_metrics"] = list(TUPLE_METRICS)
    return payload


def _image_objects(ha: Any, image: Any) -> list[Any]:
    count = int(ha.count_obj(image))
    if count <= 1:
        return [image]
    return [ha.select_obj(image, index) for index in range(1, count + 1)]


def _inspect_image(
    ha: Any,
    item: StoredObject,
    *,
    metrics: Sequence[str],
    limit: int,
    offset: int,
    pixels: Sequence[Sequence[int]],
) -> dict[str, Any]:
    images = _image_objects(ha, item.value)
    payload: dict[str, Any] = {
        "object_type": OBJECT_TYPE_IMAGE,
        "count": len(images),
        "allowed_metrics": list(IMAGE_METRICS),
    }
    first = images[0]
    # 实测：get_image_size 返回 ([width], [height]) 两个独立元组，不是一个扁平列表。
    size_raw = ha.get_image_size(first)
    width = int(size_raw[0][0])
    height = int(size_raw[1][0])
    image_type = str(ha.get_image_type(first)[0])
    channels = int(ha.count_channels(first)[0])
    domain = ha.get_domain(first)
    domain_area = int(ha.area_center(domain)[0][0])
    bbox_raw = ha.smallest_rectangle1(domain)
    bbox = [int(value[0]) for value in bbox_raw]
    payload["width"] = width
    payload["height"] = height
    payload["type"] = image_type
    payload["channels"] = channels
    if METRIC_SIZE in metrics:
        payload["size"] = {"width": width, "height": height}
    if METRIC_TYPE in metrics:
        payload["image_type"] = image_type
    if METRIC_CHANNELS in metrics:
        payload["channel_count"] = channels
    if METRIC_DOMAIN in metrics:
        payload["domain"] = {
            "area": domain_area,
            "bbox": bbox,
            "bbox_order": ["row1", "column1", "row2", "column2"],
            "is_full_domain": domain_area == width * height,
            "note": (
                "Image 的 Domain 是实际有效像素集合；intensity/min_max_gray/"
                "gray_histo/entropy_gray 都忽略它，灰度统计需要显式取交集"
            ),
        }
    if METRIC_PIXELS in metrics:
        payload["pixels"] = _sample_image_pixels(
            ha, first, pixels=pixels, width=width, height=height,
            domain=domain, limit=limit, offset=offset,
        )
    payload["precision"] = {
        "coordinate_system": "row/column，0 起；pixels 为整数像素坐标",
        "dtype": image_type,
        "gray_value_source": "halcon:get_grayval（原始像素，无重采样）",
    }
    return payload


def _sample_image_pixels(
    ha: Any,
    image: Any,
    *,
    pixels: Sequence[Sequence[int]],
    width: int,
    height: int,
    domain: Any,
    limit: int,
    offset: int,
) -> dict[str, Any]:
    """按原始坐标逐点取像素值；越界/不可序列化数值都显式编码。"""
    requested = [(int(pair[0]), int(pair[1])) for pair in pixels]
    page = requested[offset : offset + limit]
    results: list[dict[str, Any]] = []
    in_domain_flags: list[int] = []
    if page:
        rows = [row for row, _ in page]
        columns = [column for _, column in page]
        try:
            in_domain_flags = [int(value) for value in ha.test_region_points(domain, rows, columns)]
        except Exception:
            in_domain_flags = [1] * len(page)
    for position, (row, column) in enumerate(page):
        entry: dict[str, Any] = {
            "row": row,
            "column": column,
            "in_domain": bool(in_domain_flags[position]) if in_domain_flags else None,
        }
        if not (0 <= row < height and 0 <= column < width):
            entry["error"] = _error(
                KIND_PIXEL_OUT_OF_RANGE,
                f"坐标超出图像范围：width={width}, height={height}",
                row=row,
                column=column,
            )
            results.append(entry)
            continue
        try:
            raw = ha.get_grayval(image, [row], [column])
            value = raw[0] if isinstance(raw, (list, tuple)) and raw else raw
            entry["value"] = encode_scalar(value)
            if isinstance(value, float) and (value != value or value in (float("inf"), float("-inf"))):
                entry["non_finite"] = True
        except Exception as exc:
            entry["error"] = _error(
                KIND_PIXEL_OUT_OF_RANGE,
                f"取像素失败: {type(exc).__name__}: {str(exc)[:120]}",
            )
        results.append(entry)
    return {
        "requested": len(requested),
        "returned": len(results),
        "offset": offset,
        "limit": limit,
        "truncated": offset + len(results) < len(requested),
        "next_offset": offset + len(results) if offset + len(results) < len(requested) else None,
        "items": results,
        "note": "坐标约定：row 自上而下、column 自左向右，0 起；Domain 外像素在 HALCON 中仍可取到值，"
        "但 in_domain=false 时它不属于图像的 Domain",
    }


def _select_objects(ha: Any, obj: Any, indices: Sequence[int], total: int) -> Any:
    if len(indices) == total and list(indices) == list(range(1, total + 1)):
        return obj
    return ha.select_obj(obj, list(indices))


def _inspect_region(
    ha: Any,
    item: StoredObject,
    *,
    metrics: Sequence[str],
    indices: Sequence[int],
    limit: int,
    offset: int,
    point_offset: int,
    points_pageable: bool,
    deadline: _Deadline,
) -> dict[str, Any]:
    total = item.count
    payload: dict[str, Any] = {
        "object_type": OBJECT_TYPE_REGION,
        "count": total,
        "allowed_metrics": list(REGION_METRICS),
        "bbox_order": ["row1", "column1", "row2", "column2"],
        "precision": {
            "coordinate_system": "row/column，0 起；Region 为整数像素集合",
            "area_unit": "px²（整数像素个数）",
            "bbox_width": "column2 - column1 + 1（inclusive，整数像素数）",
            "bbox_height": "row2 - row1 + 1（inclusive，整数像素数）",
            "center": "HALCON area_center 的质心（浮点，亚像素精度仅表示统计意义）",
            "circularity": "HALCON circularity：4π·area/perimeter²，完全无关的形状细节不参与",
        },
    }
    if not indices:
        payload["objects"] = []
        payload["returned"] = 0
        return payload
    selected = _select_objects(ha, item.value, indices, total)
    objects: list[dict[str, Any]] = []
    for position, index in enumerate(indices):
        single = ha.select_obj(selected, position + 1)
        entry: dict[str, Any] = {"index": index}
        if METRIC_AREA in metrics:
            area = int(ha.area_center(single)[0][0])
            entry["area"] = area
        if METRIC_CENTER in metrics:
            center = ha.area_center(single)
            entry["center"] = [float(center[1][0]), float(center[2][0])]
        if METRIC_CIRCULARITY in metrics:
            entry["circularity"] = float(ha.circularity(single)[0])
        if METRIC_BBOX in metrics:
            box = ha.smallest_rectangle1(single)
            entry["bbox"] = [int(value[0]) for value in box]
            entry["bbox_width"] = entry["bbox"][3] - entry["bbox"][1] + 1
            entry["bbox_height"] = entry["bbox"][2] - entry["bbox"][0] + 1
        objects.append(entry)
    payload["objects"] = objects
    payload["returned"] = len(objects)
    if METRIC_POINTS in metrics:
        container = _region_points(
            ha, selected, indices=indices, limit=limit, offset=point_offset, deadline=deadline
        )
        _mark_point_resume(container, pageable=points_pageable)
        payload["points"] = container
    return payload


def _mark_point_resume(container: dict[str, Any], *, pageable: bool) -> None:
    """给点集容器补上续页标记，并说明下次该把 ``next_offset`` 传给哪个参数。

    点集的 ``offset`` 永远是点偏移：显式 ``object_indices`` 时它就是请求的
    ``offset``（向后兼容），按对象分页时来自独立的 ``point_offset``。
    两种模式下 ``next_offset = offset + returned`` 都可达，区别只在参数名。
    """
    if not container.get("truncated"):
        return
    offset = int(container.get("offset") or 0)
    returned = int(container.get("returned") or 0)
    if not returned:
        container["resume"] = RESUME_UNSUPPORTED
        container["next_offset"] = None
        container["resume_note"] = POINT_SET_TRUNCATED_NOTE
        return
    param = RESUME_OFFSET if pageable else RESUME_POINT_OFFSET
    container["resume"] = param
    container["next_offset"] = offset + returned
    container["resume_note"] = POINT_SET_RESUME_NOTE.format(param=param)


def _region_points(
    ha: Any,
    selected: Any,
    *,
    indices: Sequence[int],
    limit: int,
    offset: int,
    deadline: _Deadline,
) -> dict[str, Any]:
    """按 Region 逐点取原始坐标（整数像素）；受点数总量与时间预算约束。

    ``offset`` 是**点偏移**（跨对象累计），与「对象分页偏移」是两回事：
    调用方在按对象分页的请求里传 0，只在显式 ``object_indices`` 时才复用请求的
    ``offset``（那时它确实是点偏移）。两者混用会让续页游标指向错误位置。
    """
    points: list[dict[str, Any]] = []
    truncated = False
    after_offset = offset
    for position, index in enumerate(indices):
        if not deadline.check():
            truncated = True
            break
        single = ha.select_obj(selected, position + 1)
        area = int(ha.area_center(single)[0][0])
        if after_offset >= area:
            after_offset -= area
            continue
        rows, columns = ha.get_region_points(single)
        start = after_offset
        end = min(len(rows), start + max(0, limit - len(points)))
        for row, column in zip(rows[start:end], columns[start:end], strict=False):
            points.append({"object_index": index, "row": int(row), "column": int(column)})
        after_offset = 0
        if len(points) >= limit or len(rows) > end:
            truncated = len(points) >= limit or end < len(rows)
            if len(points) >= limit:
                break
    return {
        "offset": offset,
        "limit": limit,
        "returned": len(points),
        "truncated": truncated,
        "items": points,
        "note": "点按 HALCON 的 Region 像素顺序返回；跨对象连续编号，object_index 为 1 起",
    }


def _inspect_xld(
    ha: Any,
    item: StoredObject,
    *,
    metrics: Sequence[str],
    indices: Sequence[int],
    limit: int,
    offset: int,
    point_offset: int,
    points_pageable: bool,
    deadline: _Deadline,
) -> dict[str, Any]:
    total = item.count
    payload: dict[str, Any] = {
        "object_type": OBJECT_TYPE_XLD,
        "count": total,
        "classes": list(item.classes),
        "allowed_metrics": list(XLD_METRICS),
        "bbox_order": ["row1", "column1", "row2", "column2"],
        "precision": {
            "coordinate_system": "row/column，0 起；XLD 为连续坐标，亚像素浮点",
            "bbox_width": "column2 - column1（连续坐标跨度，不加 1）",
            "bbox_height": "row2 - row1（连续坐标跨度，不加 1）",
            "length": "HALCON length_xld（轮廓长度，非包围盒周长）",
        },
    }
    if not indices:
        payload["objects"] = []
        payload["returned"] = 0
        return payload
    selected = _select_objects(ha, item.value, indices, total)
    objects: list[dict[str, Any]] = []
    for position, index in enumerate(indices):
        if not deadline.check():
            payload["budget_exceeded"] = True
            break
        single = ha.select_obj(selected, position + 1)
        entry: dict[str, Any] = {"index": index}
        if METRIC_LENGTH in metrics:
            entry["length"] = float(ha.length_xld(single)[0])
        if METRIC_BBOX in metrics:
            box = ha.smallest_rectangle1_xld(single)
            entry["bbox"] = [float(value[0]) for value in box]
            entry["bbox_width"] = entry["bbox"][3] - entry["bbox"][1]
            entry["bbox_height"] = entry["bbox"][2] - entry["bbox"][0]
        rows, columns = ha.get_contour_xld(single)
        entry["point_count"] = len(rows)
        objects.append(entry)
    payload["objects"] = objects
    payload["returned"] = len(objects)
    if METRIC_CONTOURS in metrics:
        container = _xld_points(
            ha, selected, indices=indices, limit=limit, offset=point_offset, deadline=deadline
        )
        _mark_point_resume(container, pageable=points_pageable)
        payload["contours"] = container
    return payload


def _xld_points(
    ha: Any,
    selected: Any,
    *,
    indices: Sequence[int],
    limit: int,
    offset: int,
    deadline: _Deadline,
) -> dict[str, Any]:
    points: list[dict[str, Any]] = []
    truncated = False
    after_offset = offset
    for position, index in enumerate(indices):
        if not deadline.check():
            truncated = True
            break
        single = ha.select_obj(selected, position + 1)
        rows, columns = ha.get_contour_xld(single)
        if after_offset >= len(rows):
            after_offset -= len(rows)
            continue
        start = after_offset
        end = min(len(rows), start + max(0, limit - len(points)))
        for row, column in zip(rows[start:end], columns[start:end], strict=False):
            points.append(
                {"object_index": index, "row": float(row), "column": float(column)}
            )
        after_offset = 0
        if len(points) >= limit:
            truncated = True
            break
        if end < len(rows):
            truncated = True
    if len(points) >= MAX_CONTOUR_POINTS:
        truncated = True
    return {
        "offset": offset,
        "limit": limit,
        "returned": len(points),
        "truncated": truncated,
        "items": points,
        "note": "亚像素坐标原样返回（float），未做任何重采样或插值",
    }


# ---------------------------------------------------------------------------
# M10.1：Region × Image 灰度/颜色统计
# ---------------------------------------------------------------------------


def _non_finite_note(value: Any) -> bool:
    return isinstance(value, float) and (value != value or value in (float("inf"), float("-inf")))


def _percentile_values(values: Sequence[Any], percents: Sequence[float]) -> dict[str, Any]:
    """最近秩（nearest-rank）百分位，输入必须是原始像素值，不做插值。"""
    ordered = sorted(float(value) for value in values)
    total = len(ordered)
    results: dict[str, Any] = {}
    for percent in percents:
        name = f"p{percent:g}"
        if total == 0:
            results[name] = None
            continue
        rank = max(1, min(total, int(round(percent / 100.0 * total + 0.5))))
        results[name] = encode_scalar(ordered[rank - 1])
    return results


def _histogram(
    ha: Any, region: Any, image: Any, dtype: str
) -> dict[str, Any]:
    absolute, relative = ha.gray_histo(region, image)
    absolute_values = list(absolute) if isinstance(absolute, (list, tuple)) else [absolute]
    relative_values = list(relative) if isinstance(relative, (list, tuple)) else [relative]
    return {
        "bins": len(absolute_values),
        "absolute": [encode_scalar(int(value)) for value in absolute_values],
        "relative": [encode_scalar(float(value)) for value in relative_values],
        "quantized": dtype != "byte",
        "quantization_note": (
            "HALCON gray_histo 对 real/int2/uint2/int4 会量化到 256 档；"
            "这是量化后的分布，不是原始像素值的精确直方图"
            if dtype != "byte"
            else "byte 图像：256 档即为原始灰度值分布，未量化"
        ),
        "source": "halcon:gray_histo（忽略 Image Domain，已在本模块显式取交集）",
    }


def _region_stat_entry(
    ha: Any,
    *,
    index: int,
    region_single: Any,
    image: Any,
    metrics: Sequence[str],
    channel: int,
    domain_policy: str,
    dtype: str,
    percentiles: Sequence[float],
    deadline: _Deadline,
) -> dict[str, Any]:
    native_area = int(ha.area_center(region_single)[0][0])
    if domain_policy == DOMAIN_INTERSECTION:
        effective = ha.intersection(region_single, ha.get_domain(image))
    else:
        effective = region_single
    sample_count = int(ha.area_center(effective)[0][0])
    entry: dict[str, Any] = {
        "region_index": index,
        "region_area": native_area,
        "sample_count": sample_count,
        "valid_pixel_count": sample_count if STAT_VALID_PIXEL_COUNT in metrics else None,
        "channel": channel,
        "dtype": dtype,
        "domain_policy": domain_policy,
        "metrics": {},
        "sources": stat_metric_sources(metrics),
    }
    if sample_count == 0:
        entry["note"] = (
            "Region∩Domain（或 Region 本身）没有有效像素：所有灰度指标为 null。"
            "注意 HALCON intensity 对空区域返回 0.0，本模块不会把它当成真实均值"
        )
        entry["metrics"] = {name: None for name in metrics if name in REGION_STAT_METRICS}
        return entry
    values: dict[str, Any] = {}
    if STAT_MEAN in metrics or STAT_STDDEV in metrics or STAT_VARIANCE in metrics:
        mean_raw, deviation_raw = ha.intensity(effective, image)
        mean = float(mean_raw[0])
        deviation = float(deviation_raw[0])
        if STAT_MEAN in metrics:
            values[STAT_MEAN] = encode_scalar(mean)
        if STAT_STDDEV in metrics:
            values[STAT_STDDEV] = encode_scalar(deviation)
        if STAT_VARIANCE in metrics:
            values[STAT_VARIANCE] = encode_scalar(deviation * deviation)
        if _non_finite_note(mean) or _non_finite_note(deviation):
            entry["non_finite_pixels"] = True
    if STAT_MIN in metrics or STAT_MAX in metrics or STAT_RANGE in metrics:
        low_raw, high_raw, range_raw = ha.min_max_gray(effective, image, 0)
        if STAT_MIN in metrics:
            values[STAT_MIN] = encode_scalar(float(low_raw[0]))
        if STAT_MAX in metrics:
            values[STAT_MAX] = encode_scalar(float(high_raw[0]))
        if STAT_RANGE in metrics:
            values[STAT_RANGE] = encode_scalar(float(range_raw[0]))
    if STAT_PERCENTILES in metrics:
        if deadline.check():
            rows, columns = ha.get_region_points(effective)
            raw = ha.get_grayval(image, rows, columns)
            values[STAT_PERCENTILES] = _percentile_values(list(raw), percentiles)
            values[STAT_PERCENTILES]["method"] = "nearest_rank（不插值）"
            values[STAT_PERCENTILES]["requested"] = list(percentiles)
        else:
            values[STAT_PERCENTILES] = None
            entry["skipped_percentiles"] = "time_budget"
    if STAT_HISTOGRAM in metrics:
        if deadline.check():
            values[STAT_HISTOGRAM] = _histogram(ha, effective, image, dtype)
        else:
            values[STAT_HISTOGRAM] = None
            entry["skipped_histogram"] = "time_budget"
    if STAT_ENTROPY in metrics:
        if deadline.check():
            try:
                entropy_raw, anisotropy_raw = ha.entropy_gray(effective, image)
                values[STAT_ENTROPY] = {
                    "entropy": encode_scalar(float(entropy_raw[0])),
                    "anisotropy": encode_scalar(float(anisotropy_raw[0])),
                    "source": "halcon:entropy_gray",
                }
            except Exception as exc:
                code = getattr(exc, "error_code", None)
                values[STAT_ENTROPY] = {
                    "error": {
                        "kind": "unsupported_image_type",
                        "message": f"entropy_gray 不支持该图像类型 {dtype}: {str(exc)[:120]}",
                        "error_code": code,
                        "hint": "entropy_gray 本机实测仅支持 byte/int1 等；"
                        "uint2/real 报 #9001，请改用 histogram（量化）或 mean/stddev",
                    }
                }
        else:
            values[STAT_ENTROPY] = None
            entry["skipped_entropy"] = "time_budget"
    entry["metrics"] = values
    return entry


def region_statistics(
    ha: Any,
    *,
    region: Any,
    image: Any,
    job: Mapping[str, Any],
) -> dict[str, Any]:
    """Region × Image：按对象索引分页的灰度/颜色统计。

    多通道图像**必须**显式指定 ``channel``（或用 ``channel="all"`` 逐通道汇总），
    绝不隐式把 RGB 混合成灰度。
    """
    deadline = _Deadline(float(job.get("time_budget_ms") or 5000.0))
    metrics = normalize_metrics(job.get("metrics") or ())
    requested = tuple(name for name in metrics if name in REGION_STAT_METRICS)
    unsupported = tuple(
        name for name in metrics if name not in REGION_STAT_METRICS
    )
    channel_request = job.get("channel")
    domain_policy = str(job.get("domain_policy") or DOMAIN_INTERSECTION)
    limit = int(job.get("limit") or 16)
    offset = int(job.get("offset") or 0)
    percentiles = tuple(float(value) for value in (job.get("percentiles") or (50.0,)))

    channel_count = int(ha.count_channels(image)[0])
    if channel_request == "all":
        channels = list(range(1, channel_count + 1))
    elif channel_request is None:
        if channel_count > 1:
            raise ContractError(
                f"图像有 {channel_count} 个通道，必须显式指定 channel（1..{channel_count}）"
                "或 channel='all'（逐通道汇总）；不默认把多通道混合成灰度",
                kind=KIND_CHANNEL_REQUIRED,
            )
        channels = [1]
    else:
        channel = int(channel_request)
        if channel < 1 or channel > channel_count:
            raise ContractError(
                f"非法通道 {channel}：该图像有 {channel_count} 个通道",
                kind=KIND_INVALID_CHANNEL,
            )
        channels = [channel]

    total = int(ha.count_obj(region))
    explicit = [int(index) for index in (job.get("object_indices") or [])]
    if explicit:
        bad = [index for index in explicit if index < 1 or index > total]
        if bad:
            raise ContractError(
                f"object_indices 超出范围 {bad}：Region 共 {total} 个对象",
                kind=KIND_OBJECT_INDEX_OUT_OF_RANGE,
            )
        indices = explicit
    else:
        indices = _page_indices(total, offset, limit)

    image_meta = {
        "width": int(ha.get_image_size(image)[0][0]),
        "height": int(ha.get_image_size(image)[1][0]),
        "type": str(ha.get_image_type(image)[0]),
        "channels": channel_count,
        "domain_area": int(ha.area_center(ha.get_domain(image))[0][0]),
    }
    items: list[dict[str, Any]] = []
    # **按对象**分组排列（对象外层、通道内层）：`items` 的前缀因此总是对应
    # `object_indices` 的前缀，字节预算裁剪后 `next_offset` 才能连续续页，
    # 不会出现「只发了 channel 1 的一段、其余对象整体丢失」。
    channel_images: list[tuple[int, Any, str]] = []
    for channel in channels:
        channel_image = image if channel_count == 1 else ha.access_channel(image, channel)
        channel_images.append((channel, channel_image, str(ha.get_image_type(channel_image)[0])))
    if indices:
        selected = _select_objects(ha, region, indices, total)
        for position, index in enumerate(indices):
            single = ha.select_obj(selected, position + 1)
            for channel, channel_image, dtype in channel_images:
                if not deadline.check():
                    items.append(
                        {
                            "region_index": index,
                            "channel": channel,
                            "skipped": "time_budget",
                            "note": "时间预算耗尽，该对象未计算；请缩小 limit/offset 或提高 time_budget_ms",
                        }
                    )
                    continue
                items.append(
                    _region_stat_entry(
                        ha,
                        index=index,
                        region_single=single,
                        image=channel_image,
                        metrics=requested,
                        channel=channel,
                        domain_policy=domain_policy,
                        dtype=dtype,
                        percentiles=percentiles,
                        deadline=deadline,
                    )
                )
    payload: dict[str, Any] = {
        "mode": "region_stats",
        "object_type": OBJECT_TYPE_REGION,
        "count": total * len(channels),
        "region_count": total,
        "objects_total": total,
        "offset": offset,
        "limit": limit,
        "returned": len(items),
        "truncated": (offset + (len(indices) if not explicit else len(explicit))) < total
        if not explicit
        else False,
        "next_offset": (
            offset + len(indices)
            if (not explicit and offset + len(indices) < total)
            else None
        ),
        "object_indices": indices,
        "metrics_requested": list(requested),
        "allowed_metrics": list(REGION_STAT_METRICS),
        "expensive_metrics": [STAT_PERCENTILES, STAT_HISTOGRAM, STAT_ENTROPY],
        "unsupported_metrics": list(unsupported),
        "channels": channels,
        "channel_selection": (
            "all" if channel_request == "all" else channels[0]
        ),
        "domain_policy": domain_policy,
        "image": image_meta,
        "items": items,
        "variance_definition": VARIANCE_NOTE,
        "precision": {
            "coordinate_system": "row/column，0 起",
            "pixel_source": "HALCON 原始像素（intensity/min_max_gray/gray_histo/entropy_gray）",
            "domain_semantics": (
                "intersection：显式统计 Region∩Image Domain；"
                "region_only：直接统计 Region（HALCON 算子本身的语义，忽略 Image Domain），"
                "但仍受 HALCON 区域裁剪到图像尺寸的限制"
            ),
            "histogram_quantization": "byte 为原始 256 档；real/uint2/int2/int4 为量化 256 档",
        },
        "budget": deadline.as_dict(),
    }
    if unsupported:
        payload["note"] = (
            "以下指标不属于 Region×Image 统计，已忽略并列出："
            + "、".join(unsupported)
        )
    return payload


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------


def _expired(kind: str, message: str, **extra: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "ok": False,
        "status": "expired",
        "error": {"kind": kind, "message": message},
    }
    payload.update(extra)
    return payload


def inspect_objects(
    ha: Any,
    store: ObjectStore,
    job: Mapping[str, Any],
) -> dict[str, Any]:
    """``inspect_runtime`` 的 Worker 侧实现（对象检查 / Region×Image 统计）。"""
    run_id = str(job.get("run_id") or "")
    stored = store.get(run_id)
    if stored is None:
        reason = store.expired_reason(run_id)
        expected_epoch = str(job.get("expected_epoch") or "")
        if reason is None and expected_epoch and expected_epoch != store.epoch:
            reason = "worker_restarted"
        reason = reason or "not_in_worker"
        return _expired(
            KIND_OBJECT_EXPIRED,
            f"run {run_id} 的对象引用在本 Worker 中已失效（reason={reason}）",
            run_id=run_id,
            reason=reason,
            note=(
                "引用只存在于创建它的 Worker 进程与内存预算内；"
                "Worker 重启、LRU 逐出或显式释放后必须重新运行脚本"
            ),
        )
    name = str(job.get("object_name") or "")
    image_name = job.get("image_name")
    if image_name:
        return _inspect_region_stats(ha, stored, job, name=str(image_name))
    item = stored.objects.get(name)
    tuple_item = stored.tuples.get(name)
    if item is None and tuple_item is None:
        available = sorted({*stored.objects, *stored.tuples})
        return _expired(
            KIND_OBJECT_NOT_FOUND,
            f"run {run_id} 中没有名为 {name!r} 的对象或控制变量",
            run_id=run_id,
            available=available,
        )
    object_type = item.object_type if item is not None else OBJECT_TYPE_TUPLE
    requested_type = job.get("object_type")
    if requested_type and requested_type != object_type:
        return _expired(
            KIND_TYPE_MISMATCH,
            f"对象 {name!r} 的实际类型是 {object_type}，不是 {requested_type}",
            run_id=run_id,
            object_name=name,
            object_type=object_type,
            allowed_metrics=list(_allowed_for(object_type)),
        )
    metrics = _effective_metrics(object_type, job.get("metrics") or ())
    usable, unsupported = _split_metrics(object_type, metrics)
    detail = str(job.get("detail") or DETAIL_SUMMARY)
    limit = int(job.get("limit") or 16)
    offset = int(job.get("offset") or 0)
    if item is not None:
        total = item.count
    else:
        assert tuple_item is not None
        total = tuple_item.original_length
    explicit = [int(index) for index in (job.get("object_indices") or [])]
    # 点偏移与对象分页 offset 解耦：显式 object_indices 时请求的 offset 本来就是
    # 点偏移（保持向后兼容）；按对象分页时点集只看 point_offset，默认 0。
    points_pageable = bool(explicit)
    raw_point_offset = job.get("point_offset")
    point_offset = offset if points_pageable else int(raw_point_offset or 0)
    if explicit:
        bad = [index for index in explicit if index < 1 or index > max(1, total)]
        if bad:
            return _expired(
                KIND_OBJECT_INDEX_OUT_OF_RANGE,
                f"object_indices 超出范围 {bad}：对象共 {total} 个",
                run_id=run_id,
                object_name=name,
                count=total,
            )
        indices = explicit
    else:
        indices = _page_indices(total, offset, limit) if object_type in (
            OBJECT_TYPE_REGION,
            OBJECT_TYPE_XLD,
        ) else []
    deadline = _Deadline(float(job.get("time_budget_ms") or 5000.0))
    payload: dict[str, Any] = {
        "ok": True,
        "run_id": run_id,
        "object_ref": f"{run_id}:{name}",
        "object_name": name,
        "object_type": object_type,
        "mode": "objects",
        "metrics_requested": list(usable),
        "allowed_metrics": list(_allowed_for(object_type)),
        "unsupported_metrics": list(unsupported),
        "lifetime": {
            "worker_epoch": stored.epoch,
            "captured_at": stored.captured_at,
            "scope": "worker_session",
            "note": "引用仅在当前 Worker 进程内有效；Worker 重启/逐出/释放后需重新运行",
        },
        "precision": {"coordinate_system": "row/column，0 起"},
    }
    if (
        item is not None
        and object_type in (OBJECT_TYPE_REGION, OBJECT_TYPE_XLD)
        and not indices
        and (METRIC_POINTS in usable or METRIC_CONTOURS in usable)
        and offset > 0
    ):
        # 最常见的误用：把点集的 next_offset（点数）当成顶层 offset（对象偏移）续页。
        # 此时对象窗口直接落到范围外、点集根本不计算——必须显式说明，不能静默返回空。
        payload["offset_note"] = (
            f"offset={offset} 是**对象分页偏移**，已超出对象总数 {total}，因此本页没有对象/点集。"
            "点集的 next_offset 是**点偏移**，续页时请传给 point_offset（或先用 "
            "object_indices 固定对象集合，再把它传给 offset）。"
        )
    if item is None:
        assert tuple_item is not None
        payload["count"] = total
        payload.update(
            _inspect_tuple(
                tuple_item, metrics=usable, detail=detail, limit=limit, offset=offset
            )
        )
    elif object_type == OBJECT_TYPE_IMAGE:
        payload["count"] = item.count
        payload.update(
            _inspect_image(
                ha,
                item,
                metrics=usable,
                limit=limit,
                offset=offset,
                pixels=job.get("pixels") or (),
            )
        )
    elif object_type == OBJECT_TYPE_REGION:
        payload["count"] = item.count
        payload["returned"] = len(indices)
        payload["offset"] = offset
        payload["limit"] = limit
        payload["truncated"] = bool(indices) and indices[-1] < item.count
        payload["next_offset"] = offset + len(indices) if payload["truncated"] else None
        payload.update(
            _inspect_region(
                ha,
                item,
                metrics=usable,
                indices=indices,
                limit=limit,
                offset=offset,
                point_offset=point_offset,
                points_pageable=points_pageable,
                deadline=deadline,
            )
        )
    elif object_type == OBJECT_TYPE_XLD:
        payload["count"] = item.count
        payload["returned"] = len(indices)
        payload["offset"] = offset
        payload["limit"] = limit
        payload["truncated"] = bool(indices) and indices[-1] < item.count
        payload["next_offset"] = offset + len(indices) if payload["truncated"] else None
        payload.update(
            _inspect_xld(
                ha,
                item,
                metrics=usable,
                indices=indices,
                limit=limit,
                offset=offset,
                point_offset=point_offset,
                points_pageable=points_pageable,
                deadline=deadline,
            )
        )
    else:
        payload["count"] = item.count
        payload["classes"] = list(item.classes)
        payload["note"] = "该对象类不属于 image/region/xld，仅能给出对象个数"
    if unsupported:
        payload["note"] = (
            f"以下指标不适用于 {object_type}，已忽略："
            + "、".join(unsupported)
            + "；可用指标见 allowed_metrics"
        )
    payload["budget"] = deadline.as_dict()
    if str(job.get("detail") or "") == DETAIL_SUMMARY and "truncated" in payload:
        payload.setdefault("pagination_note", "detail=summary；需要逐项数据请用 detail=items")
    return payload


def _inspect_region_stats(
    ha: Any, stored: StoredRun, job: Mapping[str, Any], *, name: str
) -> dict[str, Any]:
    image_item = stored.objects.get(name)
    if image_item is None:
        return _expired(
            KIND_OBJECT_NOT_FOUND,
            f"run {stored.run_id} 中没有名为 {name!r} 的图标对象",
            run_id=stored.run_id,
            available=sorted(stored.objects),
        )
    if image_item.object_type != OBJECT_TYPE_IMAGE:
        return _expired(
            KIND_TYPE_MISMATCH,
            f"image_ref 指向的 {name!r} 是 {image_item.object_type}，不是 image",
            run_id=stored.run_id,
            object_type=image_item.object_type,
        )
    region_name = str(job.get("object_name") or "")
    region_item = stored.objects.get(region_name)
    if region_item is None:
        return _expired(
            KIND_OBJECT_NOT_FOUND,
            f"run {stored.run_id} 中没有名为 {region_name!r} 的图标对象",
            run_id=stored.run_id,
            available=sorted(stored.objects),
        )
    if region_item.object_type != OBJECT_TYPE_REGION:
        return _expired(
            KIND_TYPE_MISMATCH,
            f"region_ref 指向的 {region_name!r} 是 {region_item.object_type}，不是 region",
            run_id=stored.run_id,
            object_type=region_item.object_type,
        )
    image = (
        ha.select_obj(image_item.value, 1) if image_item.count > 1 else image_item.value
    )
    try:
        payload = region_statistics(ha, region=region_item.value, image=image, job=job)
    except ContractError as exc:
        return _expired(exc.kind, str(exc), run_id=stored.run_id)
    payload.update(
        {
            "ok": True,
            "run_id": stored.run_id,
            "region_ref": f"{stored.run_id}:{region_name}",
            "image_ref": f"{stored.run_id}:{name}",
            "object_name": region_name,
            "lifetime": {
                "worker_epoch": stored.epoch,
                "captured_at": stored.captured_at,
                "scope": "worker_session",
            },
        }
    )
    return payload


def release_objects(store: ObjectStore, job: Mapping[str, Any]) -> dict[str, Any]:
    """显式释放引用（T10-4 的「释放」路径）。"""
    run_id = str(job.get("run_id") or "")
    if run_id:
        existed = store.release(run_id)
        return {
            "ok": True,
            "run_id": run_id,
            "released": existed,
            "note": "该 run 的对象引用已释放；后续 inspect_runtime 返回 object_expired(released)",
            "remaining_runs": store.run_ids(),
        }
    released = store.release_all()
    return {
        "ok": True,
        "released_runs": released,
        "released_count": len(released),
        "note": "已释放本 Worker 全部对象引用",
        "remaining_runs": store.run_ids(),
    }


__all__ = [
    "MAX_CAPTURE_OBJECTS",
    "MAX_CONTOUR_POINTS",
    "MAX_STORED_RUNS",
    "MAX_STORED_TUPLE",
    "ObjectStore",
    "StoredObject",
    "StoredRun",
    "StoredTuple",
    "capture_run",
    "classify_iconic",
    "inspect_objects",
    "region_statistics",
    "release_objects",
]
