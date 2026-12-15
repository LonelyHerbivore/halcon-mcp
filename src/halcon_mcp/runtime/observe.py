"""M13（#34）：``run_hdevelop`` 的可选 ``observe`` —— 执行后统计与叠加预览。

设计边界（见 ``docs/runtime-mcp-interface.md`` §2.10 与 GitHub issue #34）：

- **一次执行**：捕获计划在执行前生成并随 ``RunRequest`` 一起下发，观察阶段只
  调用已存在的 Inspector / Viewport 作业，绝不重新执行 HDevelop；
- **复用而非重写**：统计走 :class:`halcon_mcp.runtime.contract.InspectRequest`，
  预览走 ``controller.view("open"/"capture")``，不复制 HALCON 分割/统计/绘图实现；
- **状态分离**：``execution`` 用 run 本身的真实结论，``observation`` 单独给出
  ``ok/partial/failed/skipped``；观察失败不改写执行结果，也不产生算法 PASS；
- **旧接口不变**：不传 ``observe`` 时本模块完全不参与。
"""

from __future__ import annotations

import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from halcon_mcp.readers.source import SourceError, parse_source
from halcon_mcp.runtime.contract import (
    DEFAULT_INSPECT_BYTES,
    DEFAULT_INSPECT_LIMIT,
    DEFAULT_TIME_BUDGET_MS,
    DETAIL_SUMMARY,
    DETAILS,
    DOMAIN_INTERSECTION,
    DOMAIN_POLICIES,
    MAX_CAPTURE_NAMES,
    MAX_INSPECT_BYTES,
    MAX_INSPECT_LIMIT,
    MAX_TIME_BUDGET_MS,
    MIN_INSPECT_BYTES,
    OBJECT_TYPE_REGION,
    OBJECT_TYPE_XLD,
    REGION_METRICS,
    REGION_STAT_METRICS,
    STATUS_OK,
    XLD_METRICS,
    ContractError,
    InspectRequest,
    normalize_metrics,
)
from halcon_mcp.runtime.viewport_contract import (
    DEFAULT_VIEWPORT_HEIGHT,
    DEFAULT_VIEWPORT_WIDTH,
    DEFAULT_ZOOM,
    LAYER_INDICES,
    LAYER_REGIONS,
    LAYER_XLD,
    MAX_VIEWPORT,
    MIN_VIEWPORT,
    default_layers,
    merge_layers,
    validate_layers,
)

# 观察请求允许的键。未知键直接拒绝：静默忽略会让 Agent 以为「已开启」。
OBSERVE_KEYS = (
    "image",
    "regions",
    "xld",
    "metrics",
    "region_stats",
    "channel",
    "domain_policy",
    "detail",
    "limit",
    "offset",
    "max_bytes",
    "time_budget_ms",
    "preview",
    "layers",
    "viewport_width",
    "viewport_height",
    "zoom",
    "aggregation",
    "max_items",
    "layout",
    "max_pixels",
    "max_dimension",
)
MAX_MOSAIC_ITEMS = 9
MAX_MOSAIC_PIXELS = 1024 * 1024
MAX_MOSAIC_DIMENSION = 1024
MAX_OBSERVE_METRICS = 32
# 预览层引用由本模块自动填充，调用方不得自带（否则会画到别的 run 的对象上）。
_OBSERVE_FORBIDDEN_LAYER_KEYS = {
    LAYER_REGIONS: ("region_ref",),
    LAYER_XLD: ("xld_ref",),
    LAYER_INDICES: ("region_ref",),
}

OBSERVATION_OK = "ok"
OBSERVATION_PARTIAL = "partial"
OBSERVATION_FAILED = "failed"
OBSERVATION_SKIPPED = "skipped"


_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _identifier(value: Any, label: str) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if not _IDENTIFIER.fullmatch(text):
        raise ContractError(f"observe.{label} 不是合法变量名: {value!r}")
    return text


def _metric_tuple(value: Any, label: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ContractError(f"observe.{label} 必须是字符串数组")
    normalized = normalize_metrics([str(item) for item in value])
    if len(normalized) > MAX_OBSERVE_METRICS:
        raise ContractError(f"observe.{label} 最多 {MAX_OBSERVE_METRICS} 个指标")
    return normalized


@dataclass(frozen=True)
class ObserveRequest:
    """``run_hdevelop(observe=...)`` 的已校验请求。

    只允许**显式**声明要观察的变量：不做自动变量识别，也不默认捕获全部 HObject。
    """

    image: str | None = None
    regions: str | None = None
    xld: str | None = None
    metrics: tuple[str, ...] = ()
    region_stats: tuple[str, ...] = ()
    channel: int | str | None = None
    domain_policy: str = DOMAIN_INTERSECTION
    detail: str = DETAIL_SUMMARY
    limit: int = DEFAULT_INSPECT_LIMIT
    offset: int = 0
    max_bytes: int = DEFAULT_INSPECT_BYTES
    time_budget_ms: float = DEFAULT_TIME_BUDGET_MS
    preview: bool = False
    layers: Mapping[str, Any] | None = None
    viewport_width: int = DEFAULT_VIEWPORT_WIDTH
    viewport_height: int = DEFAULT_VIEWPORT_HEIGHT
    zoom: float = DEFAULT_ZOOM
    aggregation: str | None = None
    max_items: int = 6
    layout: str = "grid"
    max_pixels: int = MAX_MOSAIC_PIXELS
    max_dimension: int = MAX_MOSAIC_DIMENSION

    def __post_init__(self) -> None:
        object.__setattr__(self, "image", _identifier(self.image, "image"))
        object.__setattr__(self, "regions", _identifier(self.regions, "regions"))
        object.__setattr__(self, "xld", _identifier(self.xld, "xld"))
        if not (self.image or self.regions or self.xld):
            raise ContractError(
                "observe 至少需要 image / regions / xld 之一；"
                "不做自动变量识别，也不会默认捕获全部 HObject"
            )
        metrics = _metric_tuple(self.metrics, "metrics")
        stats = _metric_tuple(self.region_stats, "region_stats")
        if metrics:
            known = set(REGION_METRICS) | set(XLD_METRICS)
            unknown = [name for name in metrics if name not in known]
            if unknown:
                raise ContractError(
                    f"observe.metrics 含未知指标: {unknown}；"
                    f"Region 可用: {list(REGION_METRICS)}，XLD 可用: {list(XLD_METRICS)}",
                    kind="unsupported_metric",
                )
            if not (self.regions or self.xld):
                raise ContractError("observe.metrics 需要同时声明 regions 或 xld")
        if stats:
            unknown_stats = [name for name in stats if name not in REGION_STAT_METRICS]
            if unknown_stats:
                raise ContractError(
                    f"observe.region_stats 含未知指标: {unknown_stats}；"
                    f"可用: {list(REGION_STAT_METRICS)}",
                    kind="unsupported_metric",
                )
            if not (self.image and self.regions):
                raise ContractError(
                    "observe.region_stats（Region×Image 灰度统计）必须同时声明 image 与 regions"
                )
        object.__setattr__(self, "metrics", metrics)
        object.__setattr__(self, "region_stats", stats)

        if self.detail not in DETAILS:
            raise ContractError(f"observe.detail 必须是 {'/'.join(DETAILS)}: {self.detail!r}")
        if self.domain_policy not in DOMAIN_POLICIES:
            raise ContractError(
                f"observe.domain_policy 必须是 {'/'.join(DOMAIN_POLICIES)}: {self.domain_policy!r}"
            )
        if isinstance(self.limit, bool) or not isinstance(self.limit, int):
            raise ContractError("observe.limit 必须是整数")
        if not 1 <= self.limit <= MAX_INSPECT_LIMIT:
            raise ContractError(f"observe.limit 必须在 1..{MAX_INSPECT_LIMIT}")
        if isinstance(self.offset, bool) or not isinstance(self.offset, int) or self.offset < 0:
            raise ContractError("observe.offset 必须是 >= 0 的整数")
        if isinstance(self.max_bytes, bool) or not isinstance(self.max_bytes, int):
            raise ContractError("observe.max_bytes 必须是整数")
        if not MIN_INSPECT_BYTES <= self.max_bytes <= MAX_INSPECT_BYTES:
            raise ContractError(
                f"observe.max_bytes 必须在 {MIN_INSPECT_BYTES}..{MAX_INSPECT_BYTES}"
            )
        budget = float(self.time_budget_ms)
        if not 0 < budget <= MAX_TIME_BUDGET_MS:
            raise ContractError(f"observe.time_budget_ms 必须在 0..{MAX_TIME_BUDGET_MS}")
        object.__setattr__(self, "time_budget_ms", budget)
        if self.channel is not None and self.channel != "all":
            value = self.channel
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ContractError("observe.channel 必须是 >=1 的整数或 'all'")

        if self.aggregation not in (None, "mosaic"):
            raise ContractError("observe.aggregation 仅支持 mosaic（省略时保持旧行为）")
        if self.layout != "grid":
            raise ContractError("observe.layout 仅支持 grid")
        for label, value, minimum, maximum in (
            ("max_items", self.max_items, 1, MAX_MOSAIC_ITEMS),
            ("max_pixels", self.max_pixels, 4096, MAX_MOSAIC_PIXELS),
            ("max_dimension", self.max_dimension, 64, MAX_MOSAIC_DIMENSION),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
                raise ContractError(f"observe.{label} 必须是 {minimum}..{maximum} 的整数")
        if not isinstance(self.preview, bool):
            raise ContractError("observe.preview 必须是布尔值")
        if self.aggregation == "mosaic":
            object.__setattr__(self, "preview", True)
        if self.preview and not self.image:
            raise ContractError(
                "observe.preview 需要 image：预览把 Region/XLD 叠加到该 Image 上"
            )
        for label, value, minimum in (
            ("viewport_width", self.viewport_width, MIN_VIEWPORT),
            ("viewport_height", self.viewport_height, MIN_VIEWPORT),
        ):
            if isinstance(value, bool) or not isinstance(value, int):
                raise ContractError(f"observe.{label} 必须是整数")
            if not minimum <= value <= MAX_VIEWPORT:
                raise ContractError(f"observe.{label} 必须在 {minimum}..{MAX_VIEWPORT}")
        zoom = float(self.zoom)
        if zoom <= 0:
            raise ContractError("observe.zoom 必须 > 0")
        object.__setattr__(self, "zoom", zoom)
        if self.layers is not None:
            self._check_layers(self.layers)

    @staticmethod
    def _check_layers(layers: Any) -> None:
        if not isinstance(layers, Mapping):
            raise ContractError("observe.layers 必须是对象")
        for name, fields in _OBSERVE_FORBIDDEN_LAYER_KEYS.items():
            patch = layers.get(name)
            if not isinstance(patch, Mapping):
                continue
            bad = [field for field in fields if field in patch]
            if bad:
                raise ContractError(
                    f"observe.layers.{name} 不能自带 {bad}：引用由 observe 按 run_id 自动填充"
                )
        # 引用稍后由本模块填入，这里先只校验图层名/颜色/alpha/尺寸等格式。
        merge_layers(base=default_layers(), update=layers)

    # -- 捕获计划 -----------------------------------------------------------

    def capture_names(self) -> tuple[str, ...]:
        """观察所需的 iconic 变量名（顺序固定、已去重）。"""
        names: list[str] = []
        for name in (self.image, self.regions, self.xld):
            if name and name not in names:
                names.append(name)
        return tuple(names)

    def requested_items(self) -> tuple[str, ...]:
        """本次真正要观察的项；用于状态汇总，不猜测未请求的内容。"""
        items: list[str] = []
        if self.regions and self.metrics:
            items.append("regions")
        if self.xld and self.metrics:
            items.append("xld")
        if self.region_stats:
            items.append("region_stats")
        if self.preview:
            items.append("preview")
        return tuple(items)

    # -- 作业参数 -----------------------------------------------------------

    def layers_for(self, *, run_id: str) -> dict[str, Any]:
        """按 run_id 填充图层引用，返回可直接交给 Viewport 的图层配置。"""
        merged = merge_layers(base=default_layers(), update=self.layers)
        if self.regions:
            merged[LAYER_REGIONS]["region_ref"] = f"{run_id}:{self.regions}"
            merged[LAYER_REGIONS]["enabled"] = True
            merged[LAYER_INDICES]["region_ref"] = f"{run_id}:{self.regions}"
        else:
            merged[LAYER_REGIONS]["enabled"] = False
            merged[LAYER_INDICES]["enabled"] = False
        if self.xld:
            merged[LAYER_XLD]["xld_ref"] = f"{run_id}:{self.xld}"
            merged[LAYER_XLD]["enabled"] = True
        else:
            merged[LAYER_XLD]["enabled"] = False
        validate_layers(merged)
        return merged


def plan_capture(
    observe: ObserveRequest | None,
    explicit_iconic: Sequence[str],
    explicit_control: Sequence[str],
) -> dict[str, Any]:
    """执行前的最小捕获计划：observe 所需 ∪ 调用方显式声明，去重且不改语义。"""
    explicit = [str(name) for name in explicit_iconic]
    from_observe = list(observe.capture_names()) if observe is not None else []
    merged: list[str] = []
    for name in (*explicit, *from_observe):
        if name not in merged:
            merged.append(name)
    if len(merged) > MAX_CAPTURE_NAMES:
        raise ContractError(f"合并后的捕获对象最多 {MAX_CAPTURE_NAMES} 个（当前 {len(merged)}）")
    return {
        "iconic": tuple(merged),
        "control": tuple(str(name) for name in explicit_control),
        "from_observe": tuple(from_observe),
        "explicit_iconic": tuple(explicit),
        "deduped": len(merged) < len(explicit) + len(from_observe),
    }


def _error_item(item: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    error = payload.get("error")
    if isinstance(error, Mapping):
        kind = str(error.get("kind") or error.get("code") or "observation_failed")
        message = str(error.get("message") or "")
    else:
        kind = "observation_failed"
        message = ""
    entry: dict[str, Any] = {"item": item, "kind": kind, "message": message}
    for key in ("reason", "available", "allowed_metrics", "unsupported_metrics"):
        if key in payload:
            entry[key] = payload[key]
    return entry


def _inspect_for(
    controller: Any,
    *,
    run_id: str,
    name: str,
    object_type: str,
    metrics: tuple[str, ...],
    request: ObserveRequest,
    timeout_seconds: float,
    cancel_event: Any = None,
) -> dict[str, Any]:
    inspect_request = InspectRequest(
        run_id=run_id,
        object_ref=name,
        object_type=object_type,
        metrics=metrics,
        detail=request.detail,
        limit=request.limit,
        offset=request.offset,
        max_bytes=request.max_bytes,
        time_budget_ms=request.time_budget_ms,
        timeout_seconds=timeout_seconds,
    )
    try:
        return dict(controller.inspect(inspect_request, cancel_event=cancel_event))
    except ContractError as exc:
        return {"ok": False, "error": {"kind": exc.kind, "message": str(exc)}}
    except Exception as exc:  # 观察失败不得掩盖执行结果
        return {"ok": False, "error": {"kind": "observation_error", "message": str(exc)[:300]}}


def _region_stats_for(
    controller: Any,
    *,
    run_id: str,
    request: ObserveRequest,
    timeout_seconds: float,
    cancel_event: Any = None,
) -> dict[str, Any]:
    inspect_request = InspectRequest(
        run_id=run_id,
        region_ref=request.regions,
        image_ref=request.image,
        metrics=request.region_stats,
        channel=request.channel,
        domain_policy=request.domain_policy,
        detail=request.detail,
        limit=request.limit,
        offset=request.offset,
        max_bytes=request.max_bytes,
        time_budget_ms=request.time_budget_ms,
        timeout_seconds=timeout_seconds,
    )
    try:
        return dict(controller.inspect(inspect_request, cancel_event=cancel_event))
    except ContractError as exc:
        return {"ok": False, "error": {"kind": exc.kind, "message": str(exc)}}
    except Exception as exc:
        return {"ok": False, "error": {"kind": "observation_error", "message": str(exc)[:300]}}


def _preview_for(
    controller: Any,
    *,
    run_id: str,
    request: ObserveRequest,
    timeout_seconds: float,
    cancel_event: Any = None,
) -> dict[str, Any]:
    view = getattr(controller, "view", None)
    if not callable(view):
        return {
            "ok": False,
            "error": {"kind": "runtime_unavailable", "message": "当前控制器不支持 Viewport"},
        }
    layers = request.layers_for(run_id=run_id)
    if request.aggregation == "mosaic":
        try:
            return dict(view(
                "mosaic",
                {
                    "run_id": run_id,
                    "image_ref": f"{run_id}:{request.image}",
                    "layers": layers,
                    "max_items": request.max_items,
                    "max_pixels": request.max_pixels,
                    "max_dimension": request.max_dimension,
                    "layout": request.layout,
                },
                timeout_seconds=timeout_seconds,
                cancel_event=cancel_event,
            ))
        except ContractError as exc:
            return {"ok": False, "error": {"kind": exc.kind, "message": str(exc)}}
        except Exception as exc:
            return {"ok": False, "error": {"kind": "preview_error", "message": str(exc)[:300]}}
    try:
        opened = dict(
            view(
                "open",
                {
                    "image_ref": f"{run_id}:{request.image}",
                    "run_id": run_id,
                    "viewport_width": request.viewport_width,
                    "viewport_height": request.viewport_height,
                    "zoom": request.zoom,
                    "layers": layers,
                },
                timeout_seconds=timeout_seconds,
                cancel_event=cancel_event,
            )
        )
    except ContractError as exc:
        return {"ok": False, "error": {"kind": exc.kind, "message": str(exc)}}
    except Exception as exc:
        return {"ok": False, "error": {"kind": "preview_error", "message": str(exc)[:300]}}
    view_id = str(opened.get("view_id") or "")
    if not opened.get("ok") or not view_id:
        return {
            "ok": False,
            "view_id": view_id or None,
            "error": _error_item("preview", opened),
        }
    try:
        captured = dict(
            view(
                "capture",
                {"view_id": view_id, "mode": "display", "include_layers": True},
                timeout_seconds=timeout_seconds,
                cancel_event=cancel_event,
            )
        )
    except ContractError as exc:
        return {"ok": False, "view_id": view_id, "error": {"kind": exc.kind, "message": str(exc)}}
    except Exception as exc:
        return {"ok": False, "view_id": view_id, "error": {"kind": "preview_error", "message": str(exc)[:300]}}
    if not captured.get("ok"):
        return {"ok": False, "view_id": view_id, "error": _error_item("preview", captured)}
    display = captured.get("display")
    return {
        "ok": True,
        "view_id": view_id,
        "diagnostic": True,
        "note": (
            "这是诊断预览：可用来观察与继续聚焦，不构成算法 PASS，也不替代正式交付图"
        ),
        "geometry": captured.get("geometry"),
        "layers_enabled": captured.get("layers_enabled"),
        "layers": layers,
        "display": display,
        "source_file_unchanged": captured.get("source_file_unchanged"),
        "source_objects_unchanged": captured.get("source_objects_unchanged"),
        "coordinate_note": captured.get("coordinate_note"),
    }


def _cancelled(cancel_event: Any) -> bool:
    """取消是否已置位；没有取消通道时永远为 False。"""
    if cancel_event is None:
        return False
    is_set = getattr(cancel_event, "is_set", None)
    return bool(is_set()) if callable(is_set) else False


_OPERATOR_OUTPUT_ARGUMENTS: dict[str, tuple[int, ...]] = {
    "concat_obj": (2,),
    "connection": (1,),
    "gen_contour_polygon_xld": (0,),
    "gen_empty_obj": (0,),
    "gen_image_const": (0,),
    "gen_rectangle1": (0,),
    "read_image": (0,),
    "read_region": (0,),
    "reduce_domain": (2,),
    "select_obj": (1,),
    "threshold": (1,),
    "zoom_image_size": (1,),
}
_OPERATOR_CALL = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\s*\((.*)\)\s*$")
_VARIABLE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _operator_arguments(text: str) -> tuple[str, list[str]] | None:
    match = _OPERATOR_CALL.fullmatch(text)
    if not match:
        return None
    operator, body = match.groups()
    arguments: list[str] = []
    start = 0
    depth = 0
    quote = ""
    escaped = False
    for index, character in enumerate(body):
        if quote:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == quote:
                quote = ""
        elif character in ("'", '"'):
            quote = character
        elif character in "([{":
            depth += 1
        elif character in ")]}":
            depth -= 1
        elif character == "," and depth == 0:
            arguments.append(body[start:index].strip())
            start = index + 1
    arguments.append(body[start:].strip())
    return operator.lower(), arguments


def loop_overwrite_warning(path: str, names: Sequence[str]) -> dict[str, Any]:
    """Best-effort source scan for observed variables overwritten inside loops."""
    try:
        document = parse_source(Path(path).read_bytes())
    except (OSError, SourceError):
        return {}
    targets = set(names)
    depth = 0
    overwritten: set[str] = set()
    for procedure in document.procedures:
        depth = 0
        for line in procedure.lines:
            if line.kind != "statement":
                continue
            text = line.text.strip()
            if re.match(r"(?:for|while|repeat)\b", text, re.IGNORECASE):
                depth += 1
            elif re.match(r"(?:endfor|endwhile|until)\b", text, re.IGNORECASE):
                depth = max(0, depth - 1)
            if not depth:
                continue
            assignment = re.match(r"([A-Za-z_][A-Za-z0-9_]*)\s*:=\s*(.*)", text)
            if (
                assignment
                and assignment[1] in targets
                and not re.search(r"\bconcat_obj\s*\(", assignment[2], re.IGNORECASE)
            ):
                overwritten.add(assignment[1])
            call = _operator_arguments(text)
            if call is None:
                continue
            operator, arguments = call
            output_positions = _OPERATOR_OUTPUT_ARGUMENTS.get(operator)
            if output_positions is None and operator.startswith(("gen_", "read_")):
                output_positions = (0,)
            for position in output_positions or ():
                if position >= len(arguments):
                    continue
                output = arguments[position]
                self_accumulating = (
                    operator == "concat_obj" and output in arguments[:2]
                )
                if _VARIABLE.fullmatch(output) and output in targets and not self_accumulating:
                    overwritten.add(output)
    overwritten_names = sorted(overwritten)
    if not overwritten_names:
        return {"last_iteration_only": False}
    return {
        "last_iteration_only": True,
        "observation_warning": (
            f"脚本循环内覆盖了 {overwritten_names}；observe 只能看到循环结束后的对象，"
            "不能自动保留每次迭代。请先用 concat_obj 显式聚合，再请求 aggregation='mosaic'。"
        ),
    }


def observe_run(
    controller: Any,
    request: ObserveRequest,
    *,
    run_result: Mapping[str, Any],
    run_id: str,
    timeout_seconds: float,
    cancel_event: Any = None,
) -> dict[str, Any]:
    """在同一 Worker epoch 上执行统计与预览；**不重新运行** HDevelop。

    ``cancel_event`` 必须透传给每个 inspect/view 作业：观察阶段同样会阻塞在
    Worker 上，不传的话「取消」要等全部观察项跑完才生效，与 Ticket #8 的取消
    语义不一致。
    """
    started = time.perf_counter()
    execution_ok = str(run_result.get("status") or "") == STATUS_OK and bool(run_result.get("ok"))
    observation: dict[str, Any] = {
        "status": OBSERVATION_SKIPPED if not execution_ok else OBSERVATION_OK,
        "requested": {
            "image": request.image,
            "regions": request.regions,
            "xld": request.xld,
            "metrics": list(request.metrics),
            "region_stats": list(request.region_stats),
            "preview": request.preview,
            "aggregation": request.aggregation,
            "max_items": request.max_items if request.aggregation else None,
            "max_pixels": request.max_pixels if request.aggregation else None,
            "max_dimension": request.max_dimension if request.aggregation else None,
            "layout": request.layout if request.aggregation else None,
            "detail": request.detail,
            "limit": request.limit,
            "offset": request.offset,
        },
        "acceptance": "not_evaluated",
        "note": (
            "observation 只报告真实对象统计与诊断预览；"
            "执行成功、观察成功都不等于算法正确，精度需独立 Golden 验收"
        ),
    }
    if not execution_ok:
        observation["reason"] = "execution_failed"
        observation["message"] = "HDevelop 执行未成功，观察已跳过（保留真实执行回执与错误位置）"
        observation["timing"] = {"observation_ms": 0.0}
        return observation

    loop_warning = loop_overwrite_warning(
        str(run_result.get("script") or ""), request.capture_names()
    )
    observation.update(loop_warning)
    results: dict[str, Any] = {}
    errors: list[dict[str, Any]] = []
    timings: dict[str, float] = {}

    for item, name, object_type in (
        ("regions", request.regions, OBJECT_TYPE_REGION),
        ("xld", request.xld, OBJECT_TYPE_XLD),
    ):
        if not name or not request.metrics:
            continue
        if _cancelled(cancel_event):
            break
        item_started = time.perf_counter()
        payload = _inspect_for(
            controller,
            run_id=run_id,
            name=name,
            object_type=object_type,
            metrics=request.metrics,
            request=request,
            timeout_seconds=timeout_seconds,
            cancel_event=cancel_event,
        )
        timings[f"{item}_ms"] = round((time.perf_counter() - item_started) * 1000, 2)
        results[item] = payload
        if not payload.get("ok"):
            errors.append(_error_item(item, payload))

    if request.region_stats and not _cancelled(cancel_event):
        item_started = time.perf_counter()
        payload = _region_stats_for(
            controller,
            run_id=run_id,
            request=request,
            timeout_seconds=timeout_seconds,
            cancel_event=cancel_event,
        )
        timings["region_stats_ms"] = round((time.perf_counter() - item_started) * 1000, 2)
        results["region_stats"] = payload
        if not payload.get("ok"):
            errors.append(_error_item("region_stats", payload))

    if request.preview and not _cancelled(cancel_event):
        item_started = time.perf_counter()
        payload = _preview_for(
            controller,
            run_id=run_id,
            request=request,
            timeout_seconds=timeout_seconds,
            cancel_event=cancel_event,
        )
        timings["preview_ms"] = round((time.perf_counter() - item_started) * 1000, 2)
        results["preview"] = payload
        if not payload.get("ok"):
            # preview 的 error 可能来自 view() 抛出的 ContractError（只有 kind/message，
            # 没有 item 键）。必须统一补上 item，否则 failed 集合会得到 "None"、
            # 全部项失败时被误判为 partial，且 succeeded 里出现实际失败项。
            errors.append(_error_item("preview", payload))

    requested = request.requested_items()
    failed = {str(entry.get("item")) for entry in errors}
    # 取消后未执行的项不能算「成功」：它连结果都没有。
    not_run = [item for item in requested if item not in results]
    succeeded = [item for item in requested if item in results and item not in failed]
    if not_run:
        # 被取消截断：已完成的项照常报告，未跑的项明确列出，状态按已有结果收敛。
        observation["not_run"] = not_run
        observation["reason"] = "cancelled"
    if not requested or (not errors and not not_run):
        observation["status"] = OBSERVATION_OK
    elif succeeded:
        observation["status"] = OBSERVATION_PARTIAL
    elif not_run and not errors:
        # 取消导致一项都没跑成：没有任何项「失败」，它们只是没执行。
        # 用 skipped 而非 failed，避免把「没跑」误报成「跑错」。
        observation["status"] = OBSERVATION_SKIPPED
    else:
        observation["status"] = OBSERVATION_FAILED

    object_refs = run_result.get("object_refs")
    observation.update(
        {
            "results": results,
            "errors": errors,
            "succeeded": succeeded,
            "failed": sorted(failed),
            "run_id": run_id,
            "worker_epoch": (object_refs or {}).get("worker_epoch")
            if isinstance(object_refs, Mapping)
            else None,
            "single_execution": {
                "hdevelop_runs": 1,
                "note": "统计与预览都在本次 run 的 Worker epoch 上读取，未重新执行脚本",
            },
            "timing": {
                "execution_ms": run_result.get("duration_ms"),
                **timings,
                "observation_ms": round((time.perf_counter() - started) * 1000, 2),
            },
        }
    )
    return observation


__all__ = [
    "MAX_OBSERVE_METRICS",
    "OBSERVATION_FAILED",
    "OBSERVATION_OK",
    "OBSERVATION_PARTIAL",
    "OBSERVATION_SKIPPED",
    "OBSERVE_KEYS",
    "ObserveRequest",
    "observe_run",
    "plan_capture",
]
