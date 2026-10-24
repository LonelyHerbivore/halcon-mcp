"""M9 Runtime 工具层：``validate_hdevelop`` / ``run_hdevelop`` / ``get_run_variables``。

与只读知识 MCP 完全分离：这三个函数**会启动 HALCON Worker 并执行脚本**，
因此只在用户显式启用的 Runtime MCP（``halcon-mcp runtime serve``）或
``halcon-mcp runtime run|validate|variables`` 里被调用。知识 MCP 的七个工具
与 stdout 协议不受影响。

返回约定（与知识 MCP 一致，便于 Agent 复用解析习惯）：

- 成功 ``ok=true``，失败 ``ok=false`` + ``error: {code, message}``；
- **业务失败也是 ``ok=false`` 但仍是结构化 JSON**，不抛异常给协议层；
- 永远带 ``relocated`` 之类的可追溯字段（run_id / 哈希 / 版本 / 耗时）。
"""

from __future__ import annotations

import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from halcon_mcp.runtime.contract import (
    CHANNEL_ALL,
    DEFAULT_INSPECT_BYTES,
    DEFAULT_INSPECT_LIMIT,
    DEFAULT_SAMPLE_LIMIT,
    DEFAULT_TIME_BUDGET_MS,
    DEFAULT_TIMEOUT_SECONDS,
    DETAIL_SUMMARY,
    DETAILS,
    DOMAIN_INTERSECTION,
    DOMAIN_POLICIES,
    MAX_INSPECT_BYTES,
    MAX_INSPECT_LIMIT,
    MAX_SAMPLE_LIMIT,
    MAX_TIME_BUDGET_MS,
    MODE_ITEMS,
    MODE_SUMMARY,
    MODES,
    OBJECT_TYPES,
    REGION_STAT_METRICS,
    ContractError,
    InspectRequest,
    RunRequest,
    SampleSpec,
    ValidateRequest,
    dumps,
    normalize_metrics,
)


class Controller(Protocol):
    """工具层依赖的最小控制器接口（便于用假实现做纯逻辑单测）。"""

    def validate(self, request: ValidateRequest, *, cancel_event: Any = None) -> dict[str, Any]:
        ...

    def run(self, request: RunRequest, *, cancel_event: Any = None) -> dict[str, Any]:
        ...

    def inspect(self, request: InspectRequest, *, cancel_event: Any = None) -> dict[str, Any]:
        ...

    def release_objects(self, run_id: str, *, cancel_event: Any = None) -> dict[str, Any]:
        ...


def _error(code: str, message: str, **extra: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {"ok": False, "error": {"code": code, "message": message}}
    payload.update(extra)
    return payload


def _clamp(value: int | None, default: int, maximum: int) -> int:
    if value is None:
        return default
    return max(1, min(int(value), maximum))


@dataclass
class RuntimeToolContext:
    """Runtime 工具的运行上下文。

    ``controller`` 为 ``None`` 表示执行未启用：三个接口都返回结构化拒绝，
    而不是静默失败或退化成「假装执行过」。
    """

    controller: Controller | None
    runs_dir: Path
    disabled_reason: str | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)

    @property
    def enabled(self) -> bool:
        return self.controller is not None

    def disabled(self) -> dict[str, Any]:
        return _error(
            "runtime_disabled",
            self.disabled_reason
            or (
                "Runtime 执行未启用。执行 HALCON 脚本需要显式开启独立 Runtime MCP："
                "运行 `halcon-mcp runtime serve`（或 CLI `halcon-mcp runtime run`），"
                "并确保 HALCON_MCP_RUNTIME_PYTHON 指向装了 mvtec-halcon 的解释器。"
            ),
        )


def validate_hdevelop(
    ctx: RuntimeToolContext,
    path: str,
    procedure: str | None = None,
    timeout_seconds: float | None = None,
) -> dict[str, Any]:
    """只加载 HDevelop 文件，返回结构/语法结论，**不执行**任何语句。"""
    if not ctx.enabled:
        return ctx.disabled()
    if not (path or "").strip():
        return _error("invalid_argument", "path 不能为空")
    try:
        request = ValidateRequest(
            script=Path(path).expanduser(),
            procedure=procedure or None,
            timeout_seconds=float(timeout_seconds or DEFAULT_TIMEOUT_SECONDS),
        )
    except (ContractError, ValueError, TypeError) as exc:
        return _error("invalid_argument", str(exc))
    assert ctx.controller is not None
    with ctx.lock:
        try:
            return ctx.controller.validate(request)
        except ContractError as exc:
            return _error("invalid_argument", str(exc))


def run_hdevelop(
    ctx: RuntimeToolContext,
    path: str,
    procedure: str | None = None,
    parameters: Mapping[str, Any] | None = None,
    iconic_inputs: Mapping[str, str] | None = None,
    constants: Mapping[str, Any] | None = None,
    outputs: list[str] | None = None,
    limit: int = DEFAULT_SAMPLE_LIMIT,
    offset: int = 0,
    mode: str = MODE_SUMMARY,
    timeout_seconds: float | None = None,
    *,
    capture_iconic: list[str] | None = None,
    capture_control: list[str] | None = None,
) -> dict[str, Any]:
    """真实执行 HDevelop 脚本并采集变量。

    参数化顺序（v0.2 计划 §M9 第 4 条）：``parameters`` / ``iconic_inputs``
    优先作为 Procedure 的输入控制/图标参数；对没有输入参数的 ``main`` 程序只能
    用 ``constants``，后者只在**隔离目录的临时 XML 副本**里改写，原文件保持
    字节不变。

    M10：``capture_iconic`` / ``capture_control`` 指定「执行成功后把哪些原始对象
    留在 Worker 里」，供之后的 ``inspect_runtime`` 按 run_id/object_ref 使用。
    不指定就不捕获——引用会占 Worker 内存，不能默认全留。
    """
    if not ctx.enabled:
        return ctx.disabled()
    if not (path or "").strip():
        return _error("invalid_argument", "path 不能为空")
    if mode not in MODES:
        return _error("invalid_argument", f"mode 必须是 {'/'.join(MODES)}: {mode!r}")
    try:
        sample = SampleSpec(
            limit=_clamp(limit, DEFAULT_SAMPLE_LIMIT, MAX_SAMPLE_LIMIT),
            offset=max(0, int(offset or 0)),
            mode=mode,
        )
        request = RunRequest(
            script=Path(path).expanduser(),
            procedure=procedure or None,
            parameters=dict(parameters or {}),
            iconic_inputs={name: Path(value) for name, value in (iconic_inputs or {}).items()},
            constants=dict(constants or {}),
            outputs=tuple(outputs or ()),
            sample=sample,
            timeout_seconds=float(timeout_seconds or DEFAULT_TIMEOUT_SECONDS),
            capture_iconic=tuple(capture_iconic or ()),
            capture_control=tuple(capture_control or ()),
        )
    except (ContractError, ValueError, TypeError) as exc:
        return _error("invalid_argument", str(exc))
    assert ctx.controller is not None
    with ctx.lock:
        try:
            result = ctx.controller.run(request)
        except ContractError as exc:
            return _error("invalid_argument", str(exc))
    # 参数被忽略时必须显式提示：Agent 常以为 "传了就会生效"。
    if request.parameters and not request.targets_procedure:
        result.setdefault("notes", []).append(
            "parameters 只在 Procedure 执行路径生效；本次执行的是 main 程序，"
            "这些输入被忽略。要改老程序里的常量请用 constants（隔离副本改写）。"
        )
    if request.constants and not result.get("constants_applied"):
        result.setdefault("notes", []).append(
            "constants 未生效：" + "；".join(f"{k}: {v}" for k, v in (
                result.get("constants_skipped") or {}
            ).items())
            if result.get("constants_skipped")
            else "constants 未生效（脚本里没有匹配的字面量赋值）"
        )
    return result


def get_run_variables(
    ctx: RuntimeToolContext,
    run_id: str,
    names: list[str] | None = None,
    limit: int = DEFAULT_SAMPLE_LIMIT,
    offset: int = 0,
    mode: str = MODE_ITEMS,
) -> dict[str, Any]:
    """按需取某次运行已采集的变量（**不重新执行** HALCON）。"""
    if not ctx.enabled:
        return ctx.disabled()
    if mode not in MODES:
        return _error("invalid_argument", f"mode 必须是 {'/'.join(MODES)}: {mode!r}")
    from halcon_mcp.runtime.controller import RuntimeWorkerConfig, load_run, select_variables

    config = RuntimeWorkerConfig(runs_dir=ctx.runs_dir)
    try:
        record = load_run(config, run_id)
    except ContractError as exc:
        return _error("not_found", str(exc))
    return select_variables(
        record,
        list(names or []) or None,
        limit=_clamp(limit, DEFAULT_SAMPLE_LIMIT, MAX_SAMPLE_LIMIT),
        offset=max(0, int(offset or 0)),
        mode=mode,
    )


def inspect_runtime(
    ctx: RuntimeToolContext,
    run_id: str,
    object_ref: str | None = None,
    object_type: str | None = None,
    metrics: list[str] | None = None,
    region_ref: str | None = None,
    image_ref: str | None = None,
    channel: int | str | None = None,
    object_indices: list[int] | None = None,
    domain_policy: str = DOMAIN_INTERSECTION,
    detail: str = DETAIL_SUMMARY,
    limit: int = DEFAULT_INSPECT_LIMIT,
    offset: int = 0,
    point_offset: int = 0,
    pixels: list[list[int]] | None = None,
    percentiles: list[float] | None = None,
    max_bytes: int = DEFAULT_INSPECT_BYTES,
    time_budget_ms: float = DEFAULT_TIME_BUDGET_MS,
    timeout_seconds: float | None = None,
) -> dict[str, Any]:
    """M10：统一对象检查 + M10.1 Region×Image 灰度/颜色统计。

    两种模式二选一：

    - ``object_ref``：检查 HTuple / Image / Region / XLD 的属性（按 object_type
      自动给出 allowed_metrics；不适用指标返回 allowed_metrics，不编造结果）；
    - ``region_ref`` + ``image_ref``：按对象索引返回灰度/颜色统计。
    """
    if not ctx.enabled:
        return ctx.disabled()
    if not (run_id or "").strip():
        return _error("invalid_argument", "run_id 不能为空")
    if object_type is not None and object_type not in OBJECT_TYPES:
        return _error(
            "invalid_argument", f"object_type 必须是 {'/'.join(OBJECT_TYPES)}: {object_type!r}"
        )
    if detail not in DETAILS:
        return _error("invalid_argument", f"detail 必须是 {'/'.join(DETAILS)}: {detail!r}")
    if domain_policy not in DOMAIN_POLICIES:
        return _error(
            "invalid_argument",
            f"domain_policy 必须是 {'/'.join(DOMAIN_POLICIES)}: {domain_policy!r}",
        )
    normalized = normalize_metrics(metrics)
    if region_ref:
        unknown = [name for name in normalized if name not in REGION_STAT_METRICS]
        if unknown:
            return _error(
                "unsupported_metric",
                f"Region×Image 统计不支持这些指标: {unknown}；可用: {list(REGION_STAT_METRICS)}",
                allowed_metrics=list(REGION_STAT_METRICS),
            )
    if channel is not None and channel != CHANNEL_ALL:
        if isinstance(channel, str):
            try:
                channel = int(channel)
            except ValueError:
                return _error("invalid_argument", f"channel 必须是 >=1 的整数或 'all': {channel!r}")
        if isinstance(channel, bool) or not isinstance(channel, int) or channel < 1:
            return _error("invalid_argument", f"channel 必须是 >=1 的整数或 'all': {channel!r}")
    try:
        request = InspectRequest(
            run_id=run_id.strip(),
            object_ref=object_ref or None,
            object_type=object_type,
            metrics=normalized,
            region_ref=region_ref or None,
            image_ref=image_ref or None,
            channel=channel,
            object_indices=tuple(object_indices or ()) or None,
            domain_policy=domain_policy,
            detail=detail,
            limit=_clamp(limit, DEFAULT_INSPECT_LIMIT, MAX_INSPECT_LIMIT),
            offset=max(0, int(offset or 0)),
            point_offset=max(0, int(point_offset or 0)),
            pixels=tuple((int(pair[0]), int(pair[1])) for pair in (pixels or ())),
            percentiles=tuple(float(value) for value in (percentiles or (50.0,))),
            # 只夹上限：下界必须由 InspectRequest 显式拒绝（见 MIN_INSPECT_BYTES），
            # 否则「把 1 B 悄悄抬成 17 B」会让调用方以为预算被满足了。
            max_bytes=(
                DEFAULT_INSPECT_BYTES
                if max_bytes is None
                else min(int(max_bytes), MAX_INSPECT_BYTES)
            ),
            time_budget_ms=min(float(time_budget_ms or DEFAULT_TIME_BUDGET_MS), MAX_TIME_BUDGET_MS),
            timeout_seconds=float(timeout_seconds or DEFAULT_TIMEOUT_SECONDS),
        )
    except ContractError as exc:
        return _error(exc.kind, str(exc))
    except (ValueError, TypeError, IndexError) as exc:
        return _error("invalid_argument", str(exc))
    assert ctx.controller is not None
    with ctx.lock:
        try:
            return ctx.controller.inspect(request)
        except ContractError as exc:
            # 保留具体类别（cross_run_reference / object_not_found / image_required ...），
            # 否则 Agent 只能看到笼统的 invalid_argument。
            return _error(exc.kind, str(exc))


def release_runtime_objects(
    ctx: RuntimeToolContext,
    run_id: str | None = None,
) -> dict[str, Any]:
    """释放 Worker 里的对象引用（run_id 为空释放全部）。"""
    if not ctx.enabled:
        return ctx.disabled()
    assert ctx.controller is not None
    with ctx.lock:
        try:
            return ctx.controller.release_objects((run_id or "").strip())
        except ContractError as exc:
            return _error("invalid_argument", str(exc))


def dumps_tool(payload: Mapping[str, Any]) -> str:
    """与知识 MCP 的 ``tools.dumps`` 保持一致的序列化格式。"""
    return dumps(payload)


__all__ = [
    "Controller",
    "RuntimeToolContext",
    "dumps_tool",
    "get_run_variables",
    "inspect_runtime",
    "release_runtime_objects",
    "run_hdevelop",
    "validate_hdevelop",
]
