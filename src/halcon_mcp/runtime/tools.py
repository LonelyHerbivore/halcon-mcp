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
    DEFAULT_SAMPLE_LIMIT,
    DEFAULT_TIMEOUT_SECONDS,
    MAX_SAMPLE_LIMIT,
    MODE_ITEMS,
    MODE_SUMMARY,
    MODES,
    ContractError,
    RunRequest,
    SampleSpec,
    ValidateRequest,
    dumps,
)


class Controller(Protocol):
    """工具层依赖的最小控制器接口（便于用假实现做纯逻辑单测）。"""

    def validate(self, request: ValidateRequest, *, cancel_event: Any = None) -> dict[str, Any]:
        ...

    def run(self, request: RunRequest, *, cancel_event: Any = None) -> dict[str, Any]:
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
) -> dict[str, Any]:
    """真实执行 HDevelop 脚本并采集变量。

    参数化顺序（v0.2 计划 §M9 第 4 条）：``parameters`` / ``iconic_inputs``
    优先作为 Procedure 的输入控制/图标参数；对没有输入参数的 ``main`` 程序只能
    用 ``constants``，后者只在**隔离目录的临时 XML 副本**里改写，原文件保持
    字节不变。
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


def dumps_tool(payload: Mapping[str, Any]) -> str:
    """与知识 MCP 的 ``tools.dumps`` 保持一致的序列化格式。"""
    return dumps(payload)


__all__ = [
    "Controller",
    "RuntimeToolContext",
    "dumps_tool",
    "get_run_variables",
    "run_hdevelop",
    "validate_hdevelop",
]
