"""M9 Runtime 契约层：请求/结果数据模型、Tuple 采样、常量改写、失败归因。

本模块是**纯逻辑**：不导入 ``halcon``，因此可以在知识 MCP 的开发虚拟环境里被
pytest 完整覆盖；真正调用 HDevEngine 的代码在 :mod:`halcon_mcp.runtime.worker`。

四条来自 M8 实测（不得凭直觉改动）的硬约束：

1. **错误行号 = body 节点序号（1 起，含 ``<c>``）**，不是 ``<l>`` 序号，也不是
   文件物理行号。本机实测：``detect_coins.hdev`` 第 64 个 body 节点正是
   ``set_tposition``，HALCON 报 ``line: 64``；把 3 条语句前面加 1 条注释后，
   第 4 个节点的语法错误被报成 ``invalid program line: 4``。
2. **失败后禁止读 iconic 变量**：``get_iconic_var_by_name`` 会触发原生访问违例
   （``OSError: access violation``）。失败路径只读控制变量/错误信息。
3. **控制变量一律是 ``list``**（单值也是长度 1 的 list），Iconic 是 ``HObject``；
   多对象禁用 ``*_s`` 算子。
4. **相对路径会受 HALCON 改变 CWD 的影响**（M8 D1 / N2）：Worker 一律把路径
   ``resolve()`` 成绝对路径；调用方传相对路径且随之失败时，归因必须是
   ``cwd_dependent_path`` 而不是 ``path_missing``。
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import stat
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# 运行状态与退出码
# ---------------------------------------------------------------------------

STATUS_OK = "ok"
STATUS_FAILED = "failed"
STATUS_TIMEOUT = "timeout"
STATUS_CANCELLED = "cancelled"
STATUS_WORKER_CRASHED = "worker_crashed"
STATUS_REJECTED = "rejected"

STATUSES = (
    STATUS_OK,
    STATUS_FAILED,
    STATUS_TIMEOUT,
    STATUS_CANCELLED,
    STATUS_WORKER_CRASHED,
    STATUS_REJECTED,
)

# exit_status：成功 0；失败 1；超时沿用 coreutils 的 124；取消 130（SIGINT 惯例）；
# Worker 崩溃 -1。真实 HALCON 错误码只放在 failure.error_code，不塞进 exit_status。
EXIT_OK = 0
EXIT_FAILED = 1
EXIT_TIMEOUT = 124
EXIT_CANCELLED = 130
EXIT_WORKER_CRASHED = -1

STATUS_EXIT_CODES = {
    STATUS_OK: EXIT_OK,
    STATUS_FAILED: EXIT_FAILED,
    STATUS_TIMEOUT: EXIT_TIMEOUT,
    STATUS_CANCELLED: EXIT_CANCELLED,
    STATUS_WORKER_CRASHED: EXIT_WORKER_CRASHED,
    STATUS_REJECTED: EXIT_FAILED,
}

# ---------------------------------------------------------------------------
# 失败归因（在 M8 probes.classify_failure 之外补充 M9 需要的两类）
# ---------------------------------------------------------------------------

KIND_PACKAGE_MISSING = "package_missing"
KIND_INTERNAL_DEPENDENCY_MISSING = "internal_dependency_missing"
KIND_LIBRARY_MISSING = "library_missing"
KIND_VERSION_MISMATCH = "version_mismatch"
KIND_LICENSE = "license"
KIND_PROGRAM_MISSING = "program_missing"
KIND_PROGRAM_FORMAT = "program_format"
KIND_PROGRAM_SYNTAX = "program_syntax"
KIND_VARIABLE_NOT_FOUND = "variable_not_found"
KIND_PARAM_NOT_FOUND = "param_not_found"
KIND_INPUT_NOT_INITIALIZED = "input_not_initialized"
# T9-1 要求「缺图片」与其它失败可区分：HALCON 报 #5200 File not found。
KIND_INPUT_MISSING = "input_missing"
KIND_OPERATOR_PARAM = "operator_param"
KIND_DEV_OPERATOR = "dev_operator"
KIND_NATIVE_CRASH = "native_crash"
KIND_TIMEOUT = "timeout"
KIND_CANCELLED = "cancelled"
KIND_OUTPUT_LIMIT = "output_limit"
KIND_INVALID_REQUEST = "invalid_request"
# N2：相对路径 + HALCON 改变 CWD 导致的失败，必须与"文件真不存在"分开归因。
KIND_CWD_DEPENDENT_PATH = "cwd_dependent_path"
KIND_UNKNOWN = "unknown"

# 采样模式
MODE_SUMMARY = "summary"
MODE_ITEMS = "items"
MODES = (MODE_SUMMARY, MODE_ITEMS)

# Runtime 工具回执分层约定（Issue #64 / #65）：
# 适用于 validate_hdevelop / run_hdevelop / read_hdevelop_code / capture_view / edit_hdevelop_code。
# 与 inspect_runtime 的 DETAIL_SUMMARY/DETAIL_ITEMS（summary|items）保持语义独立。
RESPONSE_DETAIL_COMPACT = "compact"
RESPONSE_DETAIL_FULL = "full"
RESPONSE_DETAILS = (RESPONSE_DETAIL_COMPACT, RESPONSE_DETAIL_FULL)
DEFAULT_RESPONSE_DETAIL = RESPONSE_DETAIL_COMPACT

# Issue #68：成功后持久化轻量控制值；与 Worker 对象引用表、显式 outputs 采样独立。
CAPTURE_POLICY_LIGHTWEIGHT = "lightweight"
CAPTURE_POLICY_NONE = "none"
CAPTURE_POLICIES = (CAPTURE_POLICY_LIGHTWEIGHT, CAPTURE_POLICY_NONE)
DEFAULT_CAPTURE_POLICY = CAPTURE_POLICY_LIGHTWEIGHT
LIGHTWEIGHT_MAX_STRING_BYTES = 4096
LIGHTWEIGHT_MAX_TUPLE_ITEMS = 64
LIGHTWEIGHT_MAX_VARIABLE_BYTES = 16 * 1024
LIGHTWEIGHT_MAX_VARIABLES = 256
LIGHTWEIGHT_MAX_TOTAL_ITEMS = 4096
LIGHTWEIGHT_MAX_TOTAL_BYTES = 1024 * 1024
LIGHTWEIGHT_CAPTURE_TIME_MIN_SECONDS = 0.05
LIGHTWEIGHT_CAPTURE_TIME_MAX_SECONDS = 1.0
LIGHTWEIGHT_CAPTURE_TIME_TIMEOUT_RATIO = 0.2
LIGHTWEIGHT_CAPTURE_TIME_DESCRIPTION = (
    "轻量捕获时间预算为 min("
    f"{LIGHTWEIGHT_CAPTURE_TIME_MAX_SECONDS}, max({LIGHTWEIGHT_CAPTURE_TIME_MIN_SECONDS}, "
    f"timeout_seconds * {LIGHTWEIGHT_CAPTURE_TIME_TIMEOUT_RATIO})) 秒，使用单调时钟在每次读取前后检查；"
    "耗尽即停止后续读取，当前与剩余候选记 skipped.reason=capture_time_budget_exceeded。"
    "显式 outputs 优先采样且不占此预算；单次 getter 本身不可中断，可能超过预算并占用瞬时内存。"
    "run.json.lightweight_capture 保存 budget_ms/spent_ms/stopped_reason；回执保持精简。"
)

# 无头绘制告警（Issue #66 / 父规格 #64）：
# Runtime 的 SilentDevOperators 只记录以下绘制算子而不渲染到窗口帧缓冲；
# dev_open_window / dev_close_window / dev_get_window 属于不可见窗口管理，不触发本告警。
WARNING_DISPLAY_NOT_RENDERED = "display_not_rendered"
UNRENDERED_DEV_DISPLAY_OPS: tuple[str, ...] = (
    "dev_display",
    "dev_disp_text",
)

DEFAULT_SAMPLE_LIMIT = 16
MAX_SAMPLE_LIMIT = 500
DEFAULT_TIMEOUT_SECONDS = 60.0
MAX_TIMEOUT_SECONDS = 600.0

# 单次运行最多返回的变量个数/每个变量的最大采样长度，避免撑爆 Agent 上下文。
MAX_OUTPUT_NAMES = 64
MAX_RETURNED_ITEMS = MAX_SAMPLE_LIMIT

_ERROR_LINE = re.compile(r"in procedure: '([^']*)' line: (\d+)")
_HALCON_ERROR_CODE = re.compile(r"\b(?:HALCON|HDevEngine) error #(\d+)\b")
# Ticket #38：HDevEngine 既报单数 ``invalid program line: N``，也报复数
# ``invalid program lines: 44, 42, 45, 43``。复数的行号按 HALCON 自己的顺序原样
# 给出（**不得**排序：44,42,45,43 就是它报的顺序），去重后逐条映射。
_INVALID_LINES = re.compile(r"invalid program lines?:\s*([0-9][0-9,\s]*)")
# 装载期错误会带 procedure 身份：``Error(s) in procedure 'main':``。
_ERRORS_IN_PROCEDURE = re.compile(r"Error\(s\) in procedure '([^']*)'")
_OPERATOR_NAME = re.compile(r"line: \d+, ([A-Za-z_][A-Za-z0-9_]*):")

# 诊断数组与单条语句的长度上限：Agent 上下文预算有限，超限显式截断而不是静默丢弃。
MAX_ERRORS = 16
MAX_STATEMENT_CHARS = 200
MAX_DIAGNOSTIC_CHARS = 500

# 脚本里声明的输入文件（read_image 的第二参数是字符串字面量时才能静态发现）。
_READ_IMAGE = re.compile(
    r"\bread_image\s*\(\s*[A-Za-z_][A-Za-z0-9_]*\s*,\s*'((?:[^']|'')*)'", re.IGNORECASE
)


class ContractError(ValueError):
    """请求不合法（在启动 Worker 之前就该拒绝）。

    ``field`` 只给能定位到具体请求字段的校验用（例如 ``iconic_inputs.Image``），
    工具层会把它搬进 ``error.field``；``kind`` 决定 ``error.code`` 与 ``error.kind``。
    """

    def __init__(
        self,
        message: str,
        *,
        kind: str = KIND_INVALID_REQUEST,
        field: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.field = field
        self.details = details or {}


def lightweight_capture_budget_seconds(timeout_seconds: float) -> float:
    """从本次运行时限派生自动捕获预算（Issue #72）。"""
    return min(
        LIGHTWEIGHT_CAPTURE_TIME_MAX_SECONDS,
        max(
            LIGHTWEIGHT_CAPTURE_TIME_MIN_SECONDS,
            timeout_seconds * LIGHTWEIGHT_CAPTURE_TIME_TIMEOUT_RATIO,
        ),
    )


def validate_response_detail(detail: Any) -> str:
    """校验 Runtime 工具响应分层参数 ``detail``（``compact`` / ``full``）。"""
    if not isinstance(detail, str) or detail not in RESPONSE_DETAILS:
        raise ContractError(
            f"detail 必须是 {'/'.join(RESPONSE_DETAILS)}: {detail!r}",
            kind="invalid_argument",
            field="detail",
        )
    return detail


# Issue #69：validate_hdevelop / run_hdevelop 的 compact 回执裁剪规则。
# 裁剪只作用于工具层返回给调用方的回执；controller 落盘的 run.json 与 detail="full" 始终完整。
_WORKER_COMPACT_OMIT_KEYS: tuple[str, ...] = ("deadline", "timing")
_RUN_COMPACT_OMIT_KEYS: tuple[str, ...] = (
    "request",
    "sample",
    "available_control_vars",
    "inputs_note",
)


def _compact_worker_summary(worker: Mapping[str, Any]) -> dict[str, Any]:
    """裁剪 ``worker`` 内部调度明细，保留进程/生命周期摘要与非空异常诊断。"""
    summary: dict[str, Any] = {}
    for key, value in worker.items():
        if key in _WORKER_COMPACT_OMIT_KEYS:
            continue
        if key == "stdout" and isinstance(value, Mapping) and value.get("available") is False:
            continue
        if key == "stderr_tail" and value == "":
            continue
        summary[key] = value
    return summary


def aggregate_dev_calls(dev_calls: Sequence[str] | Mapping[str, Any]) -> dict[str, int]:
    """将平铺的 ``dev_calls`` 列表聚合为按键名升序稳定的频次字典（Issue #69）。

    若输入已是映射（例如幂等调用），仍按键名升序返回新的 ``dict[str, int]``。
    """
    counts: dict[str, int] = {}
    if isinstance(dev_calls, Mapping):
        for name in sorted(dev_calls):
            counts[str(name)] = int(dev_calls[name])
        return counts
    for call in dev_calls:
        name = str(call)
        counts[name] = counts.get(name, 0) + 1
    return {name: counts[name] for name in sorted(counts)}


def _compact_validate_target(
    target: Mapping[str, Any], *, script: Any, script_sha256: Any
) -> dict[str, Any]:
    """裁剪 ``validate_hdevelop`` 中 ``target`` 与顶层/候选完全重复的字段。

    仅在值与顶层 ``script``/``script_sha256`` 或原件字段一致时省略重复项；
    若候选快照与原件出现差异则保留差异字段，避免丢失诊断信号。
    """
    file_sha = target.get("file_sha256")
    procedures = target.get("procedures")
    compacted: dict[str, Any] = {}
    for key, value in target.items():
        if key == "candidate_file":
            continue
        if key == "source_file" and script is not None and value == script:
            continue
        if key == "file_sha256" and script_sha256 is not None and value == script_sha256:
            continue
        if key == "candidate_sha256" and file_sha is not None and value == file_sha:
            continue
        if key == "candidate_procedures" and procedures is not None and value == procedures:
            continue
        compacted[key] = value
    return compacted


def compact_validate_result(result: Mapping[str, Any]) -> dict[str, Any]:
    """生成 ``validate_hdevelop(detail="compact")`` 精简回执（Issue #69）。

    - ``environment`` 中的内置 procedure 全量清单（``initial_loaded_procedures`` /
      ``initial_available_procedures``）替换为对应计数，保留版本、关键路径与 Worker 标识；
    - ``worker`` 保留摘要与非空排障信息，省略内部单调时钟/不可用 stdout 明细；
    - ``target`` 省略与顶层/候选一致的重复路径、哈希与 procedure 镜像（保留接口与差异项）；
    - 完整保留 ``coverage``、脚本 SHA、procedure 清单、依赖绑定与失败诊断等判定信息；
    - 不修改输入字典，磁盘 ``run.json`` 与 ``detail="full"`` 保持完整。
    """
    script = result.get("script")
    script_sha256 = result.get("script_sha256")
    compacted: dict[str, Any] = {}
    for key, value in result.items():
        if key == "environment" and isinstance(value, Mapping):
            env: dict[str, Any] = {}
            for env_key, env_value in value.items():
                if env_key == "initial_loaded_procedures" and isinstance(env_value, (list, tuple)):
                    env["initial_loaded_procedures_count"] = len(env_value)
                elif env_key == "initial_available_procedures" and isinstance(
                    env_value, (list, tuple)
                ):
                    env["initial_available_procedures_count"] = len(env_value)
                else:
                    env[env_key] = env_value
            compacted[key] = env
        elif key == "target" and isinstance(value, Mapping):
            compacted[key] = _compact_validate_target(
                value, script=script, script_sha256=script_sha256
            )
        elif key == "worker" and isinstance(value, Mapping):
            compacted[key] = _compact_worker_summary(value)
        else:
            compacted[key] = value
    return compacted


def compact_run_result(result: Mapping[str, Any]) -> dict[str, Any]:
    """生成 ``run_hdevelop(detail="compact")`` 精简回执（Issue #69）。

    - ``dev_calls`` 聚合为按算子名升序稳定的频次字典；
    - 省略 ``request`` / ``sample`` 回显、``available_control_vars``（仅 ``full`` 返回）
      与重复固定说明（``inputs_note``、``object_refs.note``、``capture_plan.note``）；
    - 当 ``object_refs`` 已提供且 ``objects`` 无捕获错误时，省略与 ``object_refs`` 重复的
      ``objects`` 块；若存在捕获失败（``error`` 或非空 ``capture_errors``）则保留；
    - ``worker`` 保留摘要与非空排障信息；
    - 完整保留 ``warnings``（Issue #66）、``failure``、``variables``、关键 SHA/耗时与
      ``run_dir``/``run_json`` 路径；不修改输入字典，磁盘 ``run.json`` 与 ``detail="full"`` 完整。
    """
    has_object_refs = isinstance(result.get("object_refs"), Mapping)
    compacted: dict[str, Any] = {}
    for key, value in result.items():
        if key in _RUN_COMPACT_OMIT_KEYS:
            continue
        if key == "dev_calls" and (
            isinstance(value, Mapping)
            or (isinstance(value, Sequence) and not isinstance(value, (str, bytes)))
        ):
            compacted[key] = aggregate_dev_calls(value)
        elif key == "object_refs" and isinstance(value, Mapping):
            compacted[key] = {k: v for k, v in value.items() if k != "note"}
        elif key == "objects" and isinstance(value, Mapping):
            has_capture_error = bool(value.get("error")) or bool(value.get("capture_errors"))
            if has_object_refs and not has_capture_error:
                continue
            compacted[key] = dict(value)
        elif key == "capture_plan" and isinstance(value, Mapping):
            compacted[key] = {k: v for k, v in value.items() if k != "note"}
        elif key == "worker" and isinstance(value, Mapping):
            compacted[key] = _compact_worker_summary(value)
        else:
            compacted[key] = value
    return compacted


def compact_capture_result(result: Mapping[str, Any]) -> dict[str, Any]:
    """成功截图去重；失败保持完整，坐标与源信息集中于 ``geometry``/``view.source``（#71）。"""
    compacted = dict(result)
    if result.get("ok") is not True:
        return compacted
    view = result.get("view", {})
    geometry = result.get("geometry", {})
    if not isinstance(view, Mapping) or not isinstance(geometry, Mapping):
        return compacted
    if "source" in result and "source" in view and result["source"] == view["source"]:
        compacted.pop("source")
    transform = geometry.get("row_column_transform", {})
    display = result.get("display")
    if isinstance(display, Mapping):
        display = dict(display)
        if "row_column_transform" in display and display["row_column_transform"] == transform:
            display.pop("row_column_transform")
        paint_layers = display.get("paint_layers")
        if isinstance(paint_layers, Mapping) and paint_layers.get("layers") == view.get("layers"):
            display["paint_layers"] = {k: v for k, v in paint_layers.items() if k != "layers"}
        compacted["display"] = display
    native = result.get("native_roi")
    roi = geometry.get("native_roi")
    if isinstance(native, Mapping) and isinstance(roi, Mapping) and isinstance(transform, Mapping):
        native = dict(native)
        if native.get("coordinate_space") == "source" and all(
            key in native and key in roi and native[key] == roi[key]
            for key in ("row1", "column1", "row2", "column2")
        ):
            native.pop("origin_mapping", None)
        for key in ("row1", "column1", "row2", "column2", "width", "height"):
            if key in native and native[key] == roi.get(key):
                native.pop(key)
        for key, canonical in (("row_column_order", "roi_order"), ("inclusive", "roi_inclusive")):
            if key in native and native[key] == transform.get(canonical):
                native.pop(key)
        compacted["native_roi"] = native
    return compacted


def compact_edit_result(result: Mapping[str, Any]) -> dict[str, Any]:
    """成功提交仅返回 diff 统计；dry-run、失败与底层完整结果保持原样（#71）。"""
    compacted = dict(result)
    if not result.get("ok") or result.get("dry_run") is not False:
        return compacted
    diff = result.get("diff")
    if isinstance(diff, str):
        # unified_diff 的前两行是文件头；hunk 内以 +++/--- 开头的正文仍计入增删行。
        lines = diff.splitlines()[2:]
        compacted.pop("diff")
        compacted["diff_summary"] = {
            "files_changed": int(bool(result.get("changed", diff))),
            "hunks": sum(line.startswith("@@ ") for line in lines),
            "lines_added": sum(line.startswith("+") for line in lines),
            "lines_removed": sum(line.startswith("-") for line in lines),
        }
    elif result.get("mode") == "create" and result.get("created"):
        # procedures 来自完整候选；preview.code 可能已在 8000 字符处截断。
        compacted.pop("preview", None)
        compacted["diff_summary"] = {
            "files_changed": 1,
            "hunks": 1,
            "lines_added": sum(item["body_lines"] for item in result["procedures"]),
            "lines_removed": 0,
        }
    return compacted


def build_display_warnings(dev_calls: Sequence[str] | None) -> list[dict[str, Any]]:
    """根据 ``dev_calls`` 组装无头绘制告警列表（Issue #66）。

    只在出现被拦截记录但未实际渲染的绘制调用（``dev_display`` / ``dev_disp_text``）
    时返回结构化告警；没有绘制调用时返回空列表（调用方据此省略 ``warnings`` 字段）。
    """
    if not dev_calls:
        return []
    counts: dict[str, int] = {}
    for op in UNRENDERED_DEV_DISPLAY_OPS:
        count = sum(1 for call in dev_calls if call == op)
        if count > 0:
            counts[op] = count
    if not counts:
        return []
    total = sum(counts.values())
    summary = ", ".join(f"{name}: {count}" for name, count in counts.items())
    return [
        {
            "code": WARNING_DISPLAY_NOT_RENDERED,
            "message": (
                f"Runtime 无头执行拦截记录了 {total} 次绘制调用但未渲染（{summary}）。"
                "无头窗口下调用 dump_window_image 会得到空窗口（不含 dev_display 的图像/区域）；"
                "请改用受支持的预览或显式写图路径。"
            ),
            "ignored_calls": counts,
            "total_ignored_calls": total,
            "dump_window_image_note": (
                "dev_open_window 创建的是不可见空窗口，dev_display/dev_disp_text 不会绘制到窗口缓冲，"
                "直接调用 dump_window_image 会得到空窗口（或仅含直接写入窗口的文字，缺少底图与区域叠加）。"
            ),
            "alternatives": [
                {
                    "method": "observe",
                    "usage": "run_hdevelop(observe={image, regions/xld, preview: true}) 在同一次执行中获取统计与诊断叠加图",
                },
                {
                    "method": "open_view + capture_view",
                    "usage": "通过 capture_iconic 留存引用后，用 open_view(image_ref=..., layers=...) 与 capture_view 渲染图层并取图",
                },
                {
                    "method": "write_image",
                    "usage": "在脚本中对目标图像对象显式调用 write_image 落盘（需叠加区域时先 paint_region/paint_xld 再 write_image）",
                },
            ],
        }
    ]


def _text(exc: BaseException) -> str:
    return f"{type(exc).__module__}.{type(exc).__name__}: {exc}"


def describe_diagnostic_error(exc: BaseException, *, stage: str) -> dict[str, Any]:
    """附加诊断只记录限长、可序列化的原因，保留调用方的主异常。"""
    try:
        message = str(exc)
    except Exception:
        message = "异常消息不可读取"
    payload: dict[str, Any] = {
        "stage": stage,
        "error_type": type(exc).__name__,
        "message": message[:MAX_DIAGNOSTIC_CHARS],
        "message_truncated": len(message) > MAX_DIAGNOSTIC_CHARS,
    }
    if isinstance(exc, ImportError) and isinstance(exc.name, str):
        payload["module"] = exc.name[:MAX_DIAGNOSTIC_CHARS]
    return payload


def runtime_error_code(exc: BaseException) -> int | None:
    """优先保留绑定的数值码，缺失时只采信 HALCON 明确标识的错误码。"""
    code = _optional_int(getattr(exc, "error_code", None))
    if code is not None:
        return code
    found = _HALCON_ERROR_CODE.search(str(exc))
    if found:
        try:
            return int(found.group(1))
        except ValueError:
            pass
    return None


def classify_runtime_error(
    exc: BaseException,
    *,
    program_missing_hint: bool = False,
    relative_path_used: bool = False,
    cwd_changed: bool = False,
) -> tuple[str, str]:
    """把执行期异常映射成 M9 归因，返回 ``(kind, detail)``。

    与 M8 ``probes.classify_failure`` 的区别：这里额外处理 N2 的 CWD 边界，
    并区分「程序文件真不存在」与「相对路径被 HALCON 改 CWD 后失效」。
    ``relative_path_used`` / ``cwd_changed`` 由 Worker 侧观测后传入，纯逻辑
    单测可以任意组合这两个开关。
    """
    name = type(exc).__name__
    message = str(exc)
    code = runtime_error_code(exc)

    if isinstance(exc, ModuleNotFoundError):
        module = exc.name
        if not module:
            missing = re.fullmatch(r"No module named ['\"]([^'\"]+)['\"]", message)
            module = missing.group(1) if missing else None
        if module == "halcon":
            return KIND_PACKAGE_MISSING, "Runtime 环境没有安装官方绑定 mvtec-halcon"
        if module == "halcon_mcp" or (module and module.startswith("halcon_mcp.")):
            return KIND_INTERNAL_DEPENDENCY_MISSING, f"Worker 发行包缺少内部依赖: {module}"
        return KIND_UNKNOWN, f"Python 依赖缺失: {_text(exc)}"
    if name == "HError" and "Unable to find any HALCON library" in message:
        return KIND_LIBRARY_MISSING, "绑定已安装但 PATH 中没有 HALCON DLL"
    if "Incompatible HALCON library versions" in message:
        return KIND_VERSION_MISMATCH, "绑定版本与 HALCON 库版本不匹配"
    if "license" in message.lower() or code == 2106:
        return KIND_LICENSE, "HALCON 授权不可用"
    if name == "OSError" and "access violation" in message:
        return KIND_NATIVE_CRASH, "原生层崩溃（读取未初始化/已释放的 iconic 变量）"

    # N2：路径类失败必须先看 CWD 边界。HALCON 在装载/执行 .hdev 时会改进程 CWD，
    # 因此「相对路径 + CWD 被动过」与「文件真不存在」是完全不同的原因。
    if "Unable to open file" in message:
        if relative_path_used or cwd_changed:
            return (
                KIND_CWD_DEPENDENT_PATH,
                "相对路径按进程 CWD 解析，而 HALCON 在装载/执行时会改变 CWD；"
                "请改用绝对路径（本 Worker 已统一 resolve，此条说明调用方传入的路径形态）",
            )
        return KIND_PROGRAM_MISSING, "HDevelop 程序文件不存在或不可读"
    if program_missing_hint and "for reading" in message:
        return KIND_PROGRAM_MISSING, "HDevelop 程序文件不存在或不可读"
    if "not a valid XML file" in message:
        return KIND_PROGRAM_FORMAT, "文件不是合法的 HDevelop XML（纯文本改名会必然失败）"
    if "invalid program line" in message:
        return KIND_PROGRAM_SYNTAX, "HDevelop 语句语法错误（HALCON 无法解析该行）"
    if code == 21060:
        return KIND_INPUT_NOT_INITIALIZED, "输入 iconic 参数未赋值就执行"
    if "no ctrl variable with name" in message or "no iconic variable with name" in message:
        return KIND_VARIABLE_NOT_FOUND, "按名称读取的变量在执行后不存在"
    if "unknown control input parameter" in message:
        return KIND_PARAM_NOT_FOUND, "Procedure 接口里没有该输入控制参数"
    if "unknown control output parameter" in message:
        return KIND_PARAM_NOT_FOUND, "Procedure 接口里没有该输出控制参数"
    if "No external procedure" in message or "No local procedure" in message:
        return KIND_PARAM_NOT_FOUND, "按名称加载的 procedure 不存在"
    if "index of iconic variable out of range" in message or (
        "index of control variable out of range" in message
    ):
        return KIND_VARIABLE_NOT_FOUND, "按序号读取超出实际变量个数"
    if "User defined error during execution" in message and "dev_" in message:
        return KIND_DEV_OPERATOR, "dev_* 在 HDevEngine 下的替代实现失败"
    # 实测：read_image 找不到文件 → #5200 "File not found"（不是 #4）。
    # 必须独立归因，否则 Agent 分不清「脚本错」与「输入图路径错」（T9-1）。
    if code == 5200 or "File not found" in message:
        return KIND_INPUT_MISSING, "脚本要读的输入文件不存在（如 read_image 的图片路径）"
    if isinstance(code, int) and (1200 <= code < 1400 or code == 3022):
        return KIND_OPERATOR_PARAM, "HALCON 算子参数类型/取值错误"
    return KIND_UNKNOWN, f"未归类的运行时异常: {_text(exc)}"


def parse_error_location(message: str) -> tuple[str | None, int | None]:
    """从 HALCON 错误消息里取 **主错误** 的 ``(procedure, body_line)``；取不到返回 None。

    ``body_line`` 是 **procedure body 的直接子节点序号（1 起，含 ``<c>``）**，
    与 HALCON 自己的 ``line:`` 编号一致（M8/M9 本机实测）。多行错误时取**第一个**
    行号作为旧标量字段的值；完整列表见 :func:`parse_error_locations`。
    """
    found = _ERROR_LINE.search(message)
    if found:
        return found.group(1), int(found.group(2))
    locations = parse_error_locations(message)
    if locations:
        return locations[0][0], locations[0][1]
    return None, None


def _reported_error_locations(message: str) -> list[tuple[str | None, int]]:
    """按消息位置合并运行错误与各 Procedure 的装载期错误，保留原始重复项。"""
    entries: list[tuple[int, str | None, int]] = [
        (match.start(), match[1], int(match[2])) for match in _ERROR_LINE.finditer(message)
    ]
    headers = list(_ERRORS_IN_PROCEDURE.finditer(message))
    for match in _INVALID_LINES.finditer(message):
        preceding = [header for header in headers if header.start() < match.start()]
        procedure = preceding[-1][1] if preceding else None
        for token in match[1].split(","):
            if token.strip().isdigit():
                entries.append((match.start(), procedure, int(token.strip())))
    return [(procedure, line) for _, procedure, line in sorted(entries, key=lambda item: item[0])]


def parse_error_locations(message: str) -> tuple[tuple[str | None, int], ...]:
    """解析所有 Procedure 分段的位置；保留引擎顺序，按身份去重，最多 16 条。"""
    return tuple(dict.fromkeys(_reported_error_locations(message)))[:MAX_ERRORS]


def parse_operator_name(message: str) -> str | None:
    """从 ``line: 64, set_tposition:`` 里取失败算子名（用于可读诊断）。"""
    found = _OPERATOR_NAME.search(message)
    return found.group(1) if found else None


# ---------------------------------------------------------------------------
# 物理行号映射
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BodyNode:
    """一个 body 直接子节点：``kind`` 为 ``statement`` / ``comment``。"""

    index: int  # 1 起，含注释
    kind: str
    text: str
    physical_line: int | None
    procedure: str | None = None


def body_nodes_per_procedure(
    script_text: str,
) -> tuple[tuple[str | None, tuple[BodyNode, ...]], ...]:
    """按**文档顺序**列出每个 procedure 的 body 节点，各自从 1 重新编号。

    Ticket #38 的硬要求：``body_line`` 是「**有关** Procedure 的 body 直接子节点
    序号」，不同 Procedure 各自编号。把多个 procedure 拼成一个连续索引会让
    ``main`` 与库函数的同名行号互相串位（#38 的错误之一）。

    XML 不合法时返回空元组——上层据此给出 ``unresolved``，绝不猜位置。
    """
    from halcon_mcp.readers.source import SourceError, parse_source

    try:
        document = parse_source(script_text)
    except (SourceError, UnicodeError):
        return ()
    return tuple(
        (
            item.name or None,
            tuple(
                BodyNode(
                    line.body_line,
                    line.kind,
                    line.text.strip(),
                    line.physical_line,
                    item.name or None,
                )
                for line in item.lines
            ),
        )
        for item in document.procedures
    )


def body_nodes(script_text: str) -> tuple[BodyNode, ...]:
    """按文档顺序列出所有 procedure 的 body 节点（**跨 procedure 连续编号**）。

    与 HALCON 自己报的 ``line:`` 一致：``detect_coins.hdev`` 的 64 号节点是
    循环体内的 ``set_tposition``（含 63 号 ``for``）。物理行号来自共享源码
    解析模型记录的元素起始位置。

    定位一律走 :func:`body_nodes_per_procedure`；本函数只保留给「单一 procedure」
    的旧调用与跨模块一致性检查（Ticket #38 前的语义）。
    """
    flat: list[BodyNode] = []
    for _name, nodes in body_nodes_per_procedure(script_text):
        for node in nodes:
            flat.append(
                BodyNode(
                    index=len(flat) + 1,
                    kind=node.kind,
                    text=node.text,
                    physical_line=node.physical_line,
                    procedure=node.procedure,
                )
            )
    return tuple(flat)


def _procedure_location_index(
    script_text: str,
) -> dict[str | None, tuple[BodyNode, ...] | None]:
    """保留重复名称的歧义状态，供单条与批量诊断共用。"""
    index: dict[str | None, tuple[BodyNode, ...] | None] = {}
    for name, nodes in body_nodes_per_procedure(script_text):
        index[name] = None if name in index else nodes
    return index


def _map_one_location(
    per_procedure: Mapping[str | None, tuple[BodyNode, ...] | None],
    procedure: str | None,
    body_line: int | None,
) -> dict[str, Any]:
    """定位**一条** HALCON 报的 ``(procedure, line)``。

    ``resolved=false`` 时 ``reason`` 一定是下面几种之一，绝不退化成「大概附近」：

    - ``xml_unparsable``：脚本 XML 解析失败；
    - ``procedure_ambiguous``：Procedure 名称重复，或未具名且存在多个候选；
    - ``procedure_not_found``：HALCON 给的 procedure 不在文件里；
    - ``line_out_of_range``：行号超出该 procedure 的 body 节点数；
    - ``no_line_in_message``：消息里没有可用行号。
    """
    payload: dict[str, Any] = {
        "procedure": procedure,
        "body_line": body_line,
        "body_line_scheme": "procedure_body_node_index",
        "physical_line": None,
        "statement": None,
        "statement_truncated": False,
        "resolved": False,
    }
    if body_line is None:
        payload["reason"] = "no_line_in_message"
        return payload
    if not per_procedure:
        payload["reason"] = "xml_unparsable"
        payload["note"] = "脚本不是合法 XML，无法把 body_line 映射到物理行"
        return payload
    if procedure is None:
        candidates = [name for name, nodes in per_procedure.items() if nodes is None or nodes]
        if len(candidates) > 1:
            payload["reason"] = "procedure_ambiguous"
            payload["candidate_procedures"] = candidates
            payload["note"] = (
                "HALCON 未给出 procedure 名，而文件里有多个 procedure；"
                "同名 body_line 可能落在任一 body 里，故不定位"
            )
            return payload
        procedure = candidates[0] if candidates else None
        payload["procedure"] = procedure
    if procedure in per_procedure and per_procedure[procedure] is None:
        payload["reason"] = "procedure_ambiguous"
        payload["candidate_procedures"] = [procedure]
        payload["note"] = f"文件里存在重复名称的 procedure {procedure!r}，无法唯一定位"
        return payload
    nodes = per_procedure.get(procedure) or ()
    if not nodes:
        payload["reason"] = "procedure_not_found"
        payload["note"] = f"文件里没有 procedure {procedure!r} 的 body 节点"
        return payload
    node = next((node for node in nodes if node.index == body_line), None)
    if node is None:
        payload["reason"] = (
            "unsupported_body_node"
            if body_line > 0 and body_line <= nodes[-1].index
            else "line_out_of_range"
        )
        payload["note"] = f"HALCON 报的 line={body_line} 超出已知 body 节点或该节点尚未可靠解释"
        return payload
    statement = node.text
    truncated = len(statement) > MAX_STATEMENT_CHARS
    payload.update(
        {
            "physical_line": node.physical_line,
            "statement": statement[:MAX_STATEMENT_CHARS],
            "statement_truncated": truncated,
            "kind": node.kind,
            "resolved": True,
        }
    )
    return payload


def map_error_location(
    script_text: str, procedure: str | None, body_line: int | None
) -> dict[str, Any]:
    """把 HALCON 的 ``(procedure, line)`` 转成可直接打开的定位信息（旧标量口径）。"""
    per_procedure = _procedure_location_index(script_text)
    return _map_one_location(per_procedure, procedure, body_line)


def map_error_locations(
    script_text: str, message: str
) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
    """把一条 HALCON 错误消息解析成 ``(errors[], 主错误, 限额信息)``。

    - ``errors``：HALCON 报的**每一条**行位置，原顺序、已去重、长度上限
      :data:`MAX_ERRORS`；每项自带 ``resolved`` 与 ``reason``；
    - 主错误：旧标量字段（``procedure`` / ``body_line`` / ``physical_line`` /
      ``statement``）只取自**第一**条，语义与 #38 之前一致；
    - 限额信息：``truncated`` / ``reported`` / ``kept`` / ``duplicates_removed``，
      截断一律显式披露，不静默丢弃。
    """
    mapping_error: dict[str, Any] | None = None
    try:
        per_procedure = _procedure_location_index(script_text)
    except Exception as exc:
        per_procedure = {}
        mapping_error = describe_diagnostic_error(exc, stage="source_mapping")
    # 位置真相源统一走 ``parse_error_locations``：它同时识别复数装载期错误
    # （``invalid program lines: 44, 42, 45, 43``）与具名运行错误
    # （``in procedure: 'main' line: N``）。#38 修前本函数只认复数形状，导致
    # 具名运行错误的旧标量字段（procedure/body_line/physical_line/statement）
    # 全部退化为 None（Tests: 具名形状回归）。
    locations = parse_error_locations(message)
    reported = _reported_error_locations(message)
    unique_total = len(dict.fromkeys(reported))
    errors: list[dict[str, Any]] = []
    protected_marker = "--protected--" in message
    for procedure, body_line in locations[:MAX_ERRORS]:
        item = _map_one_location(per_procedure, procedure, body_line)
        if protected_marker:
            item.update(
                physical_line=None,
                statement=None,
                resolved=False,
                reason="protected_source",
                note="HALCON 标记该错误行属于受保护源码",
            )
        if mapping_error is not None and not protected_marker:
            item["reason"] = "diagnostic_failed"
            item["note"] = (
                "源码位置诊断失败，无法把 body_line 映射到物理行；原因见 errors_meta.diagnostics"
            )
        item["index"] = len(errors) + 1
        errors.append(item)
    limit: dict[str, Any] = {
        "truncated": False,
        "reported": unique_total,
        "kept": len(errors),
        "duplicates_removed": False,
        "limit": MAX_ERRORS,
    }
    raw_count = len(reported)
    if raw_count > unique_total:
        limit["duplicates_removed"] = True
        limit["raw_entries"] = raw_count
    if unique_total > MAX_ERRORS:
        limit["truncated"] = True
        limit["dropped"] = unique_total - MAX_ERRORS
        limit["note"] = f"HALCON 报了 {unique_total} 条，按上限 {MAX_ERRORS} 截断"
    if mapping_error is not None:
        limit["diagnostic_status"] = "degraded"
        limit["diagnostics"] = [mapping_error]
    # 主错误 = 第一条（HALCON 报的第一个），形状与 errors[] 项一致；
    # 无任何位置时用 ``_map_one_location`` 的空结果，保持同一套字段。
    scalar = errors[0] if errors else _map_one_location(per_procedure, None, None)
    return errors, scalar, limit


# ---------------------------------------------------------------------------
# Tuple / 标量编码与采样
# ---------------------------------------------------------------------------


def encode_scalar(value: Any) -> Any:
    """把 HALCON 绑定返回的标量编码成 JSON 可表示的值。

    - ``int`` / ``str`` / ``bool`` 原样；
    - ``float`` 的 NaN/Inf 转成字符串（JSON 标准不支持；``json.dumps`` 默认会
      写出非法字面量 ``NaN``）；
    - ``HHandle``（如 ``WindowHandle``）转成 ``{"$type": "handle", ...}``，
      不把 C++ 指针塞进上下文；
    - 其它不可序列化对象退化成 ``{"$type": <类名>}``，绝不静默丢弃。
    """
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if math.isnan(value):
            return "NaN"
        if math.isinf(value):
            return "Infinity" if value > 0 else "-Infinity"
        return value
    # HHandle：不 import halcon，按属性名判断，保持本模块可在无绑定环境导入。
    type_name = type(value).__name__
    if type_name == "HHandle":
        return {
            "$type": "handle",
            "handle_type": getattr(value, "type", None) or "unknown",
        }
    if isinstance(value, (list, tuple)):
        return [encode_scalar(item) for item in value]
    return {"$type": type_name, "repr": str(value)[:120]}


def _is_float(raw: Any) -> bool:
    return isinstance(raw, float)


def summarize_values(
    values: Sequence[Any],
    *,
    limit: int = DEFAULT_SAMPLE_LIMIT,
    offset: int = 0,
    mode: str = MODE_SUMMARY,
) -> dict[str, Any]:
    """按需返回 Tuple 的表现形式：摘要 / 分页 / 截断。

    ``mode="summary"`` 只给长度、类型与首尾若干值；``mode="items"`` 按
    ``offset``/``limit`` 取真实切片。两种模式都显式给出 ``total`` /
    ``returned`` / ``truncated``，避免调用方误以为拿到了完整数组。
    """
    if mode not in MODES:
        raise ContractError(f"mode 必须是 {'/'.join(MODES)}: {mode!r}")
    if limit < 1:
        raise ContractError("limit 必须 >= 1")
    limit = min(limit, MAX_SAMPLE_LIMIT)
    offset = max(0, offset)
    total = len(values)
    element_types = sorted({type(item).__name__ for item in values})
    payload: dict[str, Any] = {
        "length": total,
        "element_types": element_types,
        "contains_float": any(_is_float(item) for item in values),
    }
    if mode == MODE_ITEMS:
        page = list(values[offset : offset + limit])
        payload.update(
            {
                "mode": MODE_ITEMS,
                "offset": offset,
                "limit": limit,
                "returned": len(page),
                "items": [encode_scalar(item) for item in page],
            }
        )
    else:
        head = list(values[:limit])
        payload.update(
            {
                "mode": MODE_SUMMARY,
                "limit": limit,
                "returned": len(head),
                "items": [encode_scalar(item) for item in head],
            }
        )
    payload["truncated"] = (offset + payload["returned"]) < total
    payload["next_offset"] = offset + payload["returned"] if payload["truncated"] else None
    return payload


def describe_value(value: Any, *, limit: int, offset: int, mode: str) -> dict[str, Any]:
    """把一个控制变量（``list``）或输出参数编码成采样结果。"""
    if isinstance(value, (list, tuple)):
        return summarize_values(list(value), limit=limit, offset=offset, mode=mode)
    return summarize_values([value], limit=limit, offset=offset, mode=mode)


# ---------------------------------------------------------------------------
# 常量改写（隔离的临时 XML 副本）
# ---------------------------------------------------------------------------


def _render_literal(value: Any) -> str:
    """把 Python 值渲染成 HDevelop 字面量。"""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            raise ContractError("常量不能是 NaN/Inf")
        return repr(value)
    if isinstance(value, str):
        # HDevelop 字符串：单引号包裹，内部单引号写两遍。
        return "'" + value.replace("'", "''") + "'"
    raise ContractError(f"常量类型不支持: {type(value).__name__}（只支持 int/float/str/bool）")


_ASSIGNMENT = re.compile(r"^(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s*:=\s*(?P<value>.+)$", re.DOTALL)


@dataclass(frozen=True)
class ConstantRewrite:
    """一次常量改写的结果：改了哪些、跳过了哪些、改写前后哈希。"""

    text: str
    applied: dict[str, Any]
    skipped: dict[str, str]
    source_sha256: str
    rewritten_sha256: str
    changed: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "applied": self.applied,
            "skipped": self.skipped,
            "source_sha256": self.source_sha256,
            "rewritten_sha256": self.rewritten_sha256,
            "changed": self.changed,
        }


def _literal_looks_typed(literal: str) -> bool:
    """判断 ``:=`` 右侧是不是「字面量」而不是表达式/循环变量。"""
    text = literal.strip()
    if not text:
        return False
    if text.startswith("'") and text.endswith("'"):
        return True
    return bool(re.fullmatch(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", text))


def rewrite_constants(script_text: str, constants: Mapping[str, Any]) -> ConstantRewrite:
    """在**内存中的 XML 文本**里改写指定常量的 ``:=`` 赋值。

    M9 的硬约束（v0.2 计划 §M9 第 4 条）：``hrun -D`` 不会覆盖程序内部的
    ``:=`` 赋值，因此兼容老程序只能改 XML 副本；**用户原始 .hdev 必须保持
    字节不变**，调用方负责把结果写到隔离目录。

    只在**第一次**匹配到 ``Name := <纯字面量>`` 时替换，其余同上形式的后续
    赋值（例如循环重设）不动，并在 ``skipped`` 里说明。右侧不是字面量
    （表达式、函数调用、另一变量）时不改写——否则会静默改变语义。
    """
    source_hash = hashlib.sha256(script_text.encode("utf-8")).hexdigest()
    if not constants:
        return ConstantRewrite(
            text=script_text,
            applied={},
            skipped={},
            source_sha256=source_hash,
            rewritten_sha256=source_hash,
            changed=False,
        )
    lines = script_text.split("\n")
    applied: dict[str, Any] = {}
    skipped: dict[str, str] = {}
    done: set[str] = set()
    for position, line in enumerate(lines):
        match = re.fullmatch(r"(\s*)<l>(.*?)</l>(\s*)", line)
        if not match:
            continue
        prefix, body, suffix = match.groups()
        assignment = _ASSIGNMENT.match(body.strip())
        if not assignment:
            continue
        name = assignment.group("name")
        if name not in constants:
            continue
        if name in done:
            skipped[name] = "已改写首次赋值，后续同名赋值保持不变"
            continue
        literal = assignment.group("value")
        if not _literal_looks_typed(literal):
            skipped[name] = f"右侧不是字面量，拒绝改写: {literal.strip()[:60]}"
            continue
        new_literal = _render_literal(constants[name])
        lines[position] = f"{prefix}<l>{name} := {new_literal}</l>{suffix}"
        applied[name] = {
            "previous_literal": literal.strip(),
            "new_literal": new_literal,
            "body_index": position + 1,
        }
        done.add(name)
    text = "\n".join(lines)
    for name in constants:
        if name not in applied and name not in skipped:
            skipped[name] = "脚本中没有找到该名称的 := 字面量赋值"
    rewritten_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return ConstantRewrite(
        text=text,
        applied=applied,
        skipped=skipped,
        source_sha256=source_hash,
        rewritten_sha256=rewritten_hash,
        changed=source_hash != rewritten_hash,
    )


# ---------------------------------------------------------------------------
# 输入文件发现与哈希
# ---------------------------------------------------------------------------


# 输入证据来源（Ticket #3 / P1）：决定一条 inputs[] 记录能支撑多强的身份结论。
INPUT_SOURCE_STATIC = "static"
INPUT_SOURCE_ICONIC = "iconic_input"
INPUT_SOURCE_DECLARED = "declared"


def discover_input_paths(script_text: str, base_dir: Path) -> tuple[Path, ...]:
    """从脚本里静态发现 ``read_image`` 的字面量路径（按脚本所在目录解析）。

    只作为**额外证据**：找不到不代表没有输入（路径可能来自变量/表达式），
    因此调用方必须把这份列表标成 ``best_effort``，不能据此断言输入完整。
    """
    found: list[Path] = []
    seen: set[str] = set()
    for match in _READ_IMAGE.finditer(script_text):
        raw = match.group(1).replace("''", "'").strip()
        if not raw:
            continue
        candidate = Path(raw)
        if not candidate.is_absolute():
            candidate = base_dir / candidate
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if str(resolved) in seen:
            continue
        seen.add(str(resolved))
        found.append(resolved)
    return tuple(found)


def file_sha256(path: Path) -> str:
    """分块计算 SHA-256；读不到时抛 ``OSError`` 由调用方处理。"""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def input_file_error(
    path: Path | str,
    field: str,
    phase: str,
    exc: OSError | RuntimeError | ValueError,
) -> dict[str, Any]:
    """声明文件的分阶段诊断，保留操作系统原始原因。"""
    if isinstance(exc, FileNotFoundError):
        code = "input_missing"
    elif isinstance(exc, PermissionError):
        code = "input_permission_denied"
    elif isinstance(exc, IsADirectoryError):
        code = "input_not_file"
    elif isinstance(exc, OSError):
        code = "input_io_error"
    else:
        code = "input_path_error"
    return {
        "code": code,
        "kind": code,
        "message": str(exc),
        "path": str(path),
        "field": field,
        "phase": phase,
        "cause": {
            "type": type(exc).__name__,
            "message": str(exc),
            "errno": getattr(exc, "errno", None),
            "winerror": getattr(exc, "winerror", None),
        },
    }


def _source_rank(source: str) -> int:
    """证据强度：真正送进执行的图标输入 > 静态字面量候选 > 调用方声明。"""
    if source == INPUT_SOURCE_ICONIC:
        return 3
    if source == INPUT_SOURCE_STATIC:
        return 2
    return 1


def _declared_input_snapshot(path: Path, field: str, phase: str) -> dict[str, Any]:
    """声明入口检查常规文件类型并采样；证据采集失败独立于脚本执行状态。"""
    entry: dict[str, Any] = {"path": str(path), "exists": None}
    try:
        info = path.stat()
        entry["exists"] = True
        if not stat.S_ISREG(info.st_mode):
            entry["error"] = {
                "code": "input_not_file",
                "kind": "input_not_file",
                "message": "声明路径须指向常规文件",
                "path": str(path),
                "field": field,
                "phase": phase,
            }
        else:
            entry["sha256"] = file_sha256(path)
            entry["bytes"] = info.st_size
    except OSError as exc:
        if isinstance(exc, FileNotFoundError):
            entry["exists"] = False
        entry["error"] = input_file_error(path, field, phase, exc)
    return entry


def snapshot_hashes(
    paths: Iterable[Path],
    *,
    declared_fields: Mapping[str, str] | None = None,
) -> dict[str, dict[str, Any]]:
    """执行**前**的输入指纹快照，按 ``str(Path)`` 建索引（Ticket #3 / P1）。

    这份快照只用于事后核对「同一路径内容是否在运行期间被换掉」，**不带来源**：
    来源是执行后才知道的事实（Worker 回执才说明哪个图标参数真的被加载），
    在执行前给它贴任何 ``INPUT_SOURCE_*`` 标签都会让记录看起来像已经确认过。
    ``declared_fields`` 为显式声明路径提供字段位置与结构化文件诊断；其余候选沿用既有采样语义。
    """
    snapshot: dict[str, dict[str, Any]] = {}
    for path in paths:
        resolved = Path(path).expanduser()
        key = str(resolved)
        if key in snapshot:
            continue
        if declared_fields and key in declared_fields:
            snapshot[key] = _declared_input_snapshot(resolved, declared_fields[key], "before")
            continue
        entry: dict[str, Any] = {
            "path": key,
            "exists": resolved.is_file(),
        }
        if entry["exists"]:
            try:
                entry["sha256"] = file_sha256(resolved)
                entry["bytes"] = resolved.stat().st_size
            except OSError as exc:
                entry["error"] = f"{type(exc).__name__}: {exc}"
        snapshot[key] = entry
    return snapshot


def hash_inputs(
    paths: Iterable[Path | tuple[Path, str]],
    *,
    declared_fields: Mapping[str, str] | None = None,
    metadata: Mapping[str, Mapping[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """为输入给出 ``path/exists/sha256/bytes/source``；声明路径附结构化文件诊断。

    ``declared_fields`` 之外的候选保持既有缺失/读取语义；声明路径的诊断独立于执行状态。

    ``source``（Ticket #3 / P1）区分**这份输入的证据等级**：

    - ``iconic_input``：Procedure 图标参数，Worker 回执确认已加载进 HCall——
      唯一能证明「执行真的用了这张图」的证据；
    - ``static``：从脚本的 ``read_image`` 字面量发现的，**只是 best_effort 候选**：
      可能位于未执行分支、也可能被执行的是另一条变量路径。不足以支撑 `matched`；
    - ``declared``：调用方在 ``extra_inputs`` 里声明的，**只是声明**，不证明脚本读过。

    同一路径被多处提到时合并成一条并保留**最强**证据：声明 A 同时又是真正加载的
    图标输入，就不该因为「调用方说了 A」而降级成 declared。
    """
    merged: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for item in paths:
        if isinstance(item, tuple):
            path, source = item[0], item[1]
        else:
            path, source = item, INPUT_SOURCE_STATIC
        key = str(Path(path))
        existing = merged.get(key)
        if existing is not None:
            if _source_rank(source) > _source_rank(str(existing.get("source") or "")):
                existing["source"] = source
            if metadata and key in metadata:
                existing.update(metadata[key])
            continue
        if declared_fields and key in declared_fields:
            entry = _declared_input_snapshot(Path(path), declared_fields[key], "after")
            entry["source"] = source
            if metadata and key in metadata:
                entry.update(metadata[key])
            merged[key] = entry
            order.append(key)
            continue
        entry = {"path": str(path), "exists": Path(path).is_file(), "source": source}
        if metadata and key in metadata:
            entry.update(metadata[key])
        if entry["exists"]:
            try:
                entry["sha256"] = file_sha256(Path(path))
                entry["bytes"] = Path(path).stat().st_size
            except OSError as exc:
                entry["error"] = f"{type(exc).__name__}: {exc}"
        merged[key] = entry
        order.append(key)
    return [merged[key] for key in order]


# ---------------------------------------------------------------------------
# 请求
# ---------------------------------------------------------------------------

_SCALAR_TYPES = (int, float, str, bool)


@dataclass(frozen=True)
class SampleSpec:
    """Tuple 采样参数。"""

    limit: int = DEFAULT_SAMPLE_LIMIT
    offset: int = 0
    mode: str = MODE_SUMMARY

    def __post_init__(self) -> None:
        if self.mode not in MODES:
            raise ContractError(f"mode 必须是 {'/'.join(MODES)}: {self.mode!r}")
        if self.limit < 1:
            raise ContractError("limit 必须 >= 1")
        if self.limit > MAX_SAMPLE_LIMIT:
            raise ContractError(f"limit 不能超过 {MAX_SAMPLE_LIMIT}")
        if self.offset < 0:
            raise ContractError("offset 必须 >= 0")

    def as_dict(self) -> dict[str, Any]:
        return {"limit": self.limit, "offset": self.offset, "mode": self.mode}


@dataclass(frozen=True)
class ValidateRequest:
    """``validate_hdevelop`` 的请求：只加载、不执行。"""

    script: Path
    procedure: str | None = None
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    validation_level: str = "body"
    expected_sha256: str | None = None

    def __post_init__(self) -> None:
        _check_timeout(self.timeout_seconds)
        if self.validation_level not in ("structure", "load", "body"):
            raise ContractError(
                "validation_level 须为 structure/load/body；执行请显式调用 run_hdevelop"
            )
        if self.procedure is not None and not re.fullmatch(
            r"[A-Za-z_][A-Za-z0-9_]*", self.procedure
        ):
            raise ContractError("procedure 须为有效过程名称")
        if self.expected_sha256 is not None and not re.fullmatch(
            r"[0-9a-f]{64}", self.expected_sha256
        ):
            raise ContractError("expected_sha256 须为小写 SHA256")


@dataclass(frozen=True)
class RunRequest:
    """``run_hdevelop`` 的请求。

    ``parameters`` 优先作为 **Procedure 输入控制参数**（``.hdvp`` 或 ``.hdev``
    里的非 main procedure）；目标是没有输入参数的 main 程序时，调用方必须改用
    ``constants``（XML 副本改写），否则返回结构化错误，不静默忽略。
    """

    script: Path
    procedure: str | None = None
    # Procedure 的输入**控制**参数（标量）。图标参数走 ``iconic_inputs``。
    parameters: Mapping[str, Any] = field(default_factory=dict)
    # Procedure 的输入**图标**参数：名称 → 本机图像文件绝对路径。
    iconic_inputs: Mapping[str, Path] = field(default_factory=dict)
    constants: Mapping[str, Any] = field(default_factory=dict)
    outputs: tuple[str, ...] = ()
    # Ticket #5：输出映射的角色→变量名。``outputs`` 是要采集的变量，映射说明
    # 「哪个变量扮演哪个评价角色」；两者分开，额外采集的变量不影响评价语义。
    output_mapping: Mapping[str, str] = field(default_factory=dict)
    # 调用方是否**显式声明**了映射。与 ``output_mapping`` 的内容分开存：省略映射
    # 和「声明了一个空映射」在内容上都是空，但语义相反（前者沿用旧推导，后者非法）。
    # 只应由从 ``*_run`` 工具入口构造请求的代码置 True；内部合成（如 sweep）按
    # 实际生效的映射落盘，不在此列。
    mapping_declared: bool = False
    sample: SampleSpec = field(default_factory=SampleSpec)
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    extra_inputs: tuple[Path, ...] = ()
    # M10：执行成功后要留在 Worker 里供 inspect_runtime 使用的对象/变量名。
    # 空表示不捕获（默认不把引用表撑大，也不做额外的 iconic 读取）。
    capture_iconic: tuple[str, ...] = ()
    capture_control: tuple[str, ...] = ()
    # Ticket #9：本次运行的**绝对截止**（``time.monotonic()`` 坐标系）。``None``
    # 表示调用方没有总时限（单次运行请求的常态）。控制器在真正开始阻塞等待
    # **之前**用 ``deadline_at - now`` 再压一次超时，因此准备阶段（读脚本、算
    # 哈希、改写隔离副本、``ensure_worker``）消耗的时间同样计入总预算，候选不会
    # 因为「clamp 发生在准备之前」而重新获得一份旧预算。
    deadline_at: float | None = None
    capture_policy: str = DEFAULT_CAPTURE_POLICY
    # 新增字段置于末尾，保留旧调用者使用的位置参数语义。
    extra_input_dirs: tuple[Path, ...] = ()

    def __post_init__(self) -> None:
        _check_timeout(self.timeout_seconds)
        if self.capture_policy not in CAPTURE_POLICIES:
            raise ContractError("capture_policy 必须是 lightweight/none", field="capture_policy")
        for name, value in self.parameters.items():
            if not _IDENTIFIER.fullmatch(name):
                raise ContractError(f"参数名不是合法标识符: {name!r}")
            if not isinstance(value, _SCALAR_TYPES):
                raise ContractError(
                    f"参数 {name} 的类型 {type(value).__name__} 不受支持（只支持 int/float/str/bool）"
                )
        for name, value in self.constants.items():
            if not _IDENTIFIER.fullmatch(name):
                raise ContractError(f"常量名不是合法标识符: {name!r}")
            if not isinstance(value, _SCALAR_TYPES):
                raise ContractError(
                    f"常量 {name} 的类型 {type(value).__name__} 不受支持（只支持 int/float/str/bool）"
                )
        for name, path in self.iconic_inputs.items():
            if not _IDENTIFIER.fullmatch(name):
                raise ContractError(f"图标参数名不是合法标识符: {name!r}")
            candidate = Path(path)
            if not candidate.is_file():
                raise ContractError(
                    f"图标参数 {name} 指向的文件不存在: {candidate}",
                    kind="input_missing",
                    field=f"iconic_inputs.{name}",
                )
        if len(self.outputs) > MAX_OUTPUT_NAMES:
            raise ContractError(f"outputs 最多 {MAX_OUTPUT_NAMES} 个")
        for name in self.outputs:
            if not _IDENTIFIER.fullmatch(name):
                raise ContractError(f"输出变量名不是合法标识符: {name!r}")
        # 输出映射：本层只守「值必须是合法 HALCON 变量名」——这是本层的职责
        # （名字要能直接交给 Worker 采集）。角色集合、四角色齐全、名字互不重复
        # 属于评价契约，由 ``experiment_contract.parse_output_mapping`` 单点定义；
        # 本模块**不再重复**那套规则（依赖方向是 experiment_contract → contract，
        # 反向导入会成环）。
        for role, name in self.output_mapping.items():
            if not isinstance(name, str) or not _IDENTIFIER.fullmatch(name):
                raise ContractError(f"output_mapping[{role}] 不是合法的 HALCON 变量名: {name!r}")
        if self.procedure is not None and not _IDENTIFIER.fullmatch(self.procedure):
            raise ContractError(f"procedure 名不是合法标识符: {self.procedure!r}")
        for name in self.capture_iconic:
            if not _IDENTIFIER.fullmatch(name):
                raise ContractError(f"capture_iconic 中的名字不是合法标识符: {name!r}")
        for name in self.capture_control:
            if not _IDENTIFIER.fullmatch(name):
                raise ContractError(f"capture_control 中的名字不是合法标识符: {name!r}")
        if len(self.capture_iconic) > MAX_CAPTURE_NAMES:
            raise ContractError(f"capture_iconic 最多 {MAX_CAPTURE_NAMES} 个")
        if len(self.capture_control) > MAX_CAPTURE_NAMES:
            raise ContractError(f"capture_control 最多 {MAX_CAPTURE_NAMES} 个")

    @property
    def targets_procedure(self) -> bool:
        """是否走 ``HDevProcedureCall`` 路径（.hdvp 或显式指定非 main procedure）。

        ``.hdev`` 里的 ``main`` 只能整体执行（``HDevProgramCall``）——它没有
        输入参数，实测对它调用 ``HDevProcedureCall`` 拿不到输出参数。
        ``.hdvp`` 是库文件，没有 ``main``，因此必然走 procedure 路径
        （procedure 名 = 文件 stem，M7/M8 实测）。
        """
        if self.script.suffix.lower() == ".hdvp":
            return True
        return self.procedure is not None and self.procedure != "main"


_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

# 一次执行最多留在 Worker 里的 iconic / 控制变量名（M10）。
MAX_CAPTURE_NAMES = 64


def _check_timeout(value: float) -> None:
    if not isinstance(value, (int, float)) or value <= 0:
        raise ContractError("timeout_seconds 必须 > 0")
    if value > MAX_TIMEOUT_SECONDS:
        raise ContractError(f"timeout_seconds 不能超过 {MAX_TIMEOUT_SECONDS}")


# ---------------------------------------------------------------------------
# 结果
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RuntimeFailure:
    """一次失败的结构化原因。``physical_line`` 可直接按行打开源文件。"""

    kind: str
    message: str
    detail: str = ""
    error_code: int | None = None
    error_type: str | None = None
    operator: str | None = None
    procedure: str | None = None
    body_line: int | None = None
    physical_line: int | None = None
    statement: str | None = None
    process_alive: bool | None = None
    # Ticket #38：HALCON 报出的**全部**错误位置（原顺序、已去重、显式截断）。
    # 旧标量字段保持既有语义（只映射主错误），新字段逐条给出 Procedure/物理行。
    errors: tuple[dict[str, Any], ...] = ()
    errors_meta: dict[str, Any] = field(default_factory=dict)
    # 生命周期/来源上下文（例如 validate 的 run_id/run_dir）不能丢在文本消息里。
    details: dict[str, Any] = field(default_factory=dict)
    # 位置归属：执行可能发生在 constants 改写后的隔离副本上，必须说明是哪一份。
    location_source: dict[str, Any] = field(default_factory=dict)
    source_file: str | None = None
    source_sha256: str | None = None
    resolved: bool = False
    reason: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "source_file": self.source_file,
            "source_sha256": self.source_sha256,
            "resolved": self.resolved,
            "reason": self.reason,
            "message": self.message,
            "detail": self.detail,
            "error_code": self.error_code,
            "error_type": self.error_type,
            "operator": self.operator,
            "procedure": self.procedure,
            "body_line": self.body_line,
            "body_line_scheme": "procedure_body_node_index",
            "physical_line": self.physical_line,
            "statement": self.statement,
            "process_alive": self.process_alive,
            "errors": [dict(item) for item in self.errors],
            "errors_meta": dict(self.errors_meta),
            **({"details": dict(self.details)} if self.details else {}),
            "location_source": dict(self.location_source),
            **(
                {
                    key: value
                    for key, value in self.errors[0].items()
                    if key
                    in (
                        "source_file",
                        "source_sha256",
                        "resolved",
                        "reason",
                        "candidate_sources",
                        "candidate_sources_meta",
                        "executed_source_file",
                        "executed_source_sha256",
                        "executed_physical_line",
                        "executed_statement",
                    )
                }
                if self.errors
                else {}
            ),
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> RuntimeFailure:
        raw_errors = raw.get("errors")
        return cls(
            kind=str(raw.get("kind") or KIND_UNKNOWN),
            source_file=_optional_str(raw.get("source_file")),
            source_sha256=_optional_str(raw.get("source_sha256")),
            resolved=raw.get("resolved") is True,
            reason=_optional_str(raw.get("reason")),
            message=str(raw.get("message") or ""),
            detail=str(raw.get("detail") or ""),
            error_code=_optional_int(raw.get("error_code")),
            error_type=_optional_str(raw.get("error_type")),
            operator=_optional_str(raw.get("operator")),
            procedure=_optional_str(raw.get("procedure")),
            body_line=_optional_int(raw.get("body_line")),
            physical_line=_optional_int(raw.get("physical_line")),
            statement=_optional_str(raw.get("statement")),
            process_alive=raw.get("process_alive")
            if isinstance(raw.get("process_alive"), bool)
            else None,
            errors=tuple(dict(item) for item in raw_errors if isinstance(item, Mapping))
            if isinstance(raw_errors, list)
            else (),
            errors_meta=dict(raw.get("errors_meta") or {})
            if isinstance(raw.get("errors_meta"), Mapping)
            else {},
            details=dict(raw.get("details") or {})
            if isinstance(raw.get("details"), Mapping)
            else {},
            location_source=dict(raw.get("location_source") or {})
            if isinstance(raw.get("location_source"), Mapping)
            else {},
        )


def _optional_int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _optional_str(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def new_run_id(now: datetime | None = None) -> str:
    """生成可排序的 run_id：``run_<UTC 时间戳>_<8 位随机>``。"""
    stamp = (now or datetime.now(UTC)).strftime("%Y%m%dT%H%M%S%f")
    return f"run_{stamp}_{uuid.uuid4().hex[:8]}"


@dataclass
class RunRecord:
    """一次运行的全部可追溯信息；落盘为 ``<run_dir>/run.json``。"""

    run_id: str
    status: str
    exit_status: int
    script: str
    procedure: str | None
    mode: str
    halcon_version: str
    started_at: str
    finished_at: str
    duration_ms: float
    script_sha256: str
    executed_script_sha256: str
    executed_script: str
    isolated_copy: bool
    constants_applied: dict[str, Any] = field(default_factory=dict)
    constants_skipped: dict[str, str] = field(default_factory=dict)
    inputs: list[dict[str, Any]] = field(default_factory=list)
    variables: dict[str, dict[str, Any]] = field(default_factory=dict)
    iconic: dict[str, dict[str, Any]] = field(default_factory=dict)
    failure: RuntimeFailure | None = None
    worker: dict[str, Any] = field(default_factory=dict)
    sample: dict[str, Any] = field(default_factory=dict)
    request: dict[str, Any] = field(default_factory=dict)
    source_unchanged: bool = True

    def as_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "status": self.status,
            "exit_status": self.exit_status,
            "script": self.script,
            "procedure": self.procedure,
            "mode": self.mode,
            "halcon_version": self.halcon_version,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "duration_ms": self.duration_ms,
            "script_sha256": self.script_sha256,
            "executed_script_sha256": self.executed_script_sha256,
            "executed_script": self.executed_script,
            "isolated_copy": self.isolated_copy,
            "constants_applied": self.constants_applied,
            "constants_skipped": self.constants_skipped,
            "inputs": self.inputs,
            "inputs_note": (
                "由脚本内 read_image 字面量路径静态发现，best_effort；"
                "路径来自变量或表达式时不会出现在此列表"
            ),
            "variables": self.variables,
            "iconic": self.iconic,
            "failure": self.failure.as_dict() if self.failure is not None else None,
            "worker": self.worker,
            "sample": self.sample,
            "request": self.request,
            "source_unchanged": self.source_unchanged,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> RunRecord:
        failure = raw.get("failure")
        return cls(
            run_id=str(raw["run_id"]),
            status=str(raw.get("status") or STATUS_FAILED),
            exit_status=int(raw.get("exit_status") or EXIT_FAILED),
            script=str(raw.get("script") or ""),
            procedure=_optional_str(raw.get("procedure")),
            mode=str(raw.get("mode") or MODE_SUMMARY),
            halcon_version=str(raw.get("halcon_version") or ""),
            started_at=str(raw.get("started_at") or ""),
            finished_at=str(raw.get("finished_at") or ""),
            duration_ms=float(raw.get("duration_ms") or 0.0),
            script_sha256=str(raw.get("script_sha256") or ""),
            executed_script_sha256=str(raw.get("executed_script_sha256") or ""),
            executed_script=str(raw.get("executed_script") or ""),
            isolated_copy=bool(raw.get("isolated_copy")),
            constants_applied=dict(raw.get("constants_applied") or {}),
            constants_skipped=dict(raw.get("constants_skipped") or {}),
            inputs=list(raw.get("inputs") or []),
            variables=dict(raw.get("variables") or {}),
            iconic=dict(raw.get("iconic") or {}),
            failure=RuntimeFailure.from_dict(failure) if isinstance(failure, Mapping) else None,
            worker=dict(raw.get("worker") or {}),
            sample=dict(raw.get("sample") or {}),
            request=dict(raw.get("request") or {}),
            source_unchanged=bool(raw.get("source_unchanged", True)),
        )


# ---------------------------------------------------------------------------
# M10：统一对象检查（Inspector）与 M10.1 Region × Image 统计
# ---------------------------------------------------------------------------

OBJECT_TYPE_TUPLE = "tuple"
OBJECT_TYPE_IMAGE = "image"
OBJECT_TYPE_REGION = "region"
OBJECT_TYPE_XLD = "xld"
OBJECT_TYPE_OTHER = "other"
OBJECT_TYPES = (
    OBJECT_TYPE_TUPLE,
    OBJECT_TYPE_IMAGE,
    OBJECT_TYPE_REGION,
    OBJECT_TYPE_XLD,
    OBJECT_TYPE_OTHER,
)

# 每种对象支持的指标。请求不支持的指标时返回 allowed_metrics，而不是编造结果。
METRIC_LENGTH = "length"
METRIC_TYPES = "types"
METRIC_ITEMS = "items"
METRIC_SIZE = "size"
METRIC_TYPE = "type"
METRIC_CHANNELS = "channels"
METRIC_DOMAIN = "domain"
METRIC_PIXELS = "pixels"
METRIC_COUNT = "count"
METRIC_AREA = "area"
METRIC_CENTER = "center"
METRIC_CIRCULARITY = "circularity"
METRIC_BBOX = "bbox"
METRIC_POINTS = "points"
METRIC_CONTOURS = "contours"

TUPLE_METRICS = (METRIC_LENGTH, METRIC_TYPES, METRIC_ITEMS)
IMAGE_METRICS = (METRIC_SIZE, METRIC_TYPE, METRIC_CHANNELS, METRIC_DOMAIN, METRIC_PIXELS)
REGION_METRICS = (
    METRIC_COUNT,
    METRIC_AREA,
    METRIC_CENTER,
    METRIC_CIRCULARITY,
    METRIC_BBOX,
    METRIC_POINTS,
)
XLD_METRICS = (METRIC_COUNT, METRIC_LENGTH, METRIC_BBOX, METRIC_CONTOURS)
OTHER_METRICS = (METRIC_COUNT,)

# M10.1：Region × Image 的 P0 指标 + 可选昂贵指标。
STAT_MEAN = "mean"
STAT_STDDEV = "stddev"
STAT_VARIANCE = "variance"
STAT_MIN = "min"
STAT_MAX = "max"
STAT_RANGE = "range"
STAT_VALID_PIXEL_COUNT = "valid_pixel_count"
STAT_PERCENTILES = "percentiles"
STAT_HISTOGRAM = "histogram"
STAT_ENTROPY = "entropy"
REGION_STAT_METRICS = (
    STAT_MEAN,
    STAT_STDDEV,
    STAT_VARIANCE,
    STAT_MIN,
    STAT_MAX,
    STAT_RANGE,
    STAT_VALID_PIXEL_COUNT,
    STAT_PERCENTILES,
    STAT_HISTOGRAM,
    STAT_ENTROPY,
)
EXPENSIVE_STAT_METRICS = (STAT_PERCENTILES, STAT_HISTOGRAM, STAT_ENTROPY)
DEFAULT_STAT_METRICS = (
    STAT_MEAN,
    STAT_STDDEV,
    STAT_VARIANCE,
    STAT_MIN,
    STAT_MAX,
    STAT_RANGE,
    STAT_VALID_PIXEL_COUNT,
)

ALLOWED_METRICS: dict[str, tuple[str, ...]] = {
    OBJECT_TYPE_TUPLE: TUPLE_METRICS,
    OBJECT_TYPE_IMAGE: IMAGE_METRICS,
    OBJECT_TYPE_REGION: REGION_METRICS,
    OBJECT_TYPE_XLD: XLD_METRICS,
    OBJECT_TYPE_OTHER: OTHER_METRICS,
}

# 每种对象在省略 metrics 时的默认返回：只给摘要，绝不默认展开全部坐标。
DEFAULT_METRICS: dict[str, tuple[str, ...]] = {
    OBJECT_TYPE_TUPLE: (METRIC_LENGTH, METRIC_TYPES, METRIC_ITEMS),
    OBJECT_TYPE_IMAGE: (METRIC_SIZE, METRIC_TYPE, METRIC_CHANNELS, METRIC_DOMAIN),
    OBJECT_TYPE_REGION: (METRIC_COUNT, METRIC_AREA, METRIC_CENTER),
    OBJECT_TYPE_XLD: (METRIC_COUNT, METRIC_LENGTH, METRIC_BBOX),
    OBJECT_TYPE_OTHER: (METRIC_COUNT,),
}

DETAIL_SUMMARY = "summary"
DETAIL_ITEMS = "items"
DETAILS = (DETAIL_SUMMARY, DETAIL_ITEMS)

DOMAIN_INTERSECTION = "intersection"
DOMAIN_REGION_ONLY = "region_only"
DOMAIN_POLICIES = (DOMAIN_INTERSECTION, DOMAIN_REGION_ONLY)

CHANNEL_ALL = "all"

DEFAULT_INSPECT_LIMIT = 16
# 对象分页上限（Region/XLD 对象个数）刻意高于 Tuple 采样上限：T10-10 要求
# 1000+ Region 能分批取完；真正的上下文保护由 max_bytes 逐级裁剪负责，
# 而 Tuple 采样仍受 MAX_SAMPLE_LIMIT=500 约束（summarize_values 内部夹取）。
MAX_INSPECT_LIMIT = 2000
DEFAULT_INSPECT_BYTES = 128 * 1024
MAX_INSPECT_BYTES = 1024 * 1024
# 字节预算的**下界**。取 128 B 而不是「一个 JSON 对象能放下」的最小值（16 B），
# 是因为介于 16 与 ~78 B 之间的预算虽然能塞进 ``{"ok": true}``，却塞不下任何
# **说明性**字段（``truncated`` / ``budget.oversized``）——那会变成「静默的成功」：
# 调用方以为拿到了结果，其实数据全被裁掉了。128 B 保证退化为骨架时仍带裁剪标记，
# 也可容纳最短的结构化错误（``{"ok": false, "error": {...}}`` ≈ 100 B）。
# 低于该值统一按参数错误拒绝（``invalid_request``），不返回必然误导或越界的响应。
MIN_INSPECT_BYTES = 128
DEFAULT_TIME_BUDGET_MS = 5000.0
MAX_TIME_BUDGET_MS = 60000.0

# 生命周期：引用只存在于**当前 Worker 会话**；以下原因导致 expired。
EXPIRY_RELEASED = "released"
EXPIRY_EVICTED = "evicted"
EXPIRY_WORKER_RESTARTED = "worker_restarted"
EXPIRY_NOT_IN_WORKER = "not_in_worker"
EXPIRY_UNKNOWN = "unknown"

KIND_OBJECT_NOT_FOUND = "object_not_found"
KIND_OBJECT_EXPIRED = "object_expired"
KIND_CROSS_RUN_REFERENCE = "cross_run_reference"
KIND_UNSUPPORTED_METRIC = "unsupported_metric"
KIND_TYPE_MISMATCH = "type_mismatch"
KIND_IMAGE_REQUIRED = "image_required"
KIND_CHANNEL_REQUIRED = "channel_required"
KIND_INVALID_CHANNEL = "invalid_channel"
KIND_PIXEL_OUT_OF_RANGE = "pixel_out_of_range"
KIND_OBJECT_INDEX_OUT_OF_RANGE = "object_index_out_of_range"

COORDINATE_NOTE = (
    "HALCON 坐标约定：row（行，自上而下）/ column（列，自左向右），0 起；"
    "Region 点为整数像素，XLD 为亚像素浮点。"
)
VARIANCE_NOTE = (
    "stddev 直接取 HALCON intensity 的 Deviation（总体标准差，除以 N）；"
    "variance = Deviation²；N=1 时 HALCON 定义 Deviation=0.0，因此方差也为 0。"
)

_OBJECT_REF_SEPARATOR = ":"


def normalize_metrics(metrics: Iterable[str] | None) -> tuple[str, ...]:
    """去重、去空白、统一小写；保持调用方给出的顺序。"""
    seen: list[str] = []
    for raw in metrics or ():
        name = str(raw).strip().lower()
        if not name or name in seen:
            continue
        seen.append(name)
    return tuple(seen)


def split_object_ref(ref: str) -> tuple[str | None, str]:
    """把 ``<run_id>:<name>`` 或 ``<name>`` 拆成 ``(run_id|None, name)``。"""
    text = (ref or "").strip()
    if not text:
        raise ContractError("object_ref 不能为空")
    if _OBJECT_REF_SEPARATOR in text:
        prefix, _, name = text.partition(_OBJECT_REF_SEPARATOR)
        prefix = prefix.strip()
        name = name.strip()
        if not prefix or not name:
            raise ContractError(f"object_ref 形式应为 <run_id>:<name>: {ref!r}")
        if not _IDENTIFIER.fullmatch(name):
            raise ContractError(f"object_ref 中的对象名不是合法标识符: {name!r}")
        return prefix, name
    if not _IDENTIFIER.fullmatch(text):
        raise ContractError(f"object_ref 不是合法标识符: {text!r}")
    return None, text


def resolve_object_ref(
    run_id: str | None, ref: str, *, label: str = "object_ref"
) -> tuple[str, str]:
    """解析引用并做跨 run 检查：带前缀的引用必须与显式 run_id 一致。"""
    prefix, name = split_object_ref(ref)
    if prefix is not None and run_id and prefix != run_id:
        raise ContractError(
            f"{label} 指向另一个 run（'{prefix}'），而本次 run_id='{run_id}'；"
            "对象引用只在所属 run 内有效",
            kind=KIND_CROSS_RUN_REFERENCE,
        )
    resolved_run = run_id or prefix
    if not resolved_run:
        raise ContractError(f"{label} 必须带 <run_id>:<name> 前缀，或同时提供 run_id")
    return resolved_run, name


@dataclass(frozen=True)
class InspectRequest:
    """``inspect_runtime`` 的请求（对象检查 / Region×Image 统计两种模式）。

    两种模式互斥：给了 ``region_ref`` 就是统计模式（必须同时给 ``image_ref``）；
    否则是对象检查模式（必须给 ``object_ref``）。
    """

    run_id: str
    object_ref: str | None = None
    object_type: str | None = None
    metrics: tuple[str, ...] = ()
    region_ref: str | None = None
    image_ref: str | None = None
    channel: int | str | None = None
    object_indices: tuple[int, ...] | None = None
    domain_policy: str = DOMAIN_INTERSECTION
    detail: str = DETAIL_SUMMARY
    limit: int = DEFAULT_INSPECT_LIMIT
    offset: int = 0
    point_offset: int = 0
    pixels: tuple[tuple[int, int], ...] = ()
    percentiles: tuple[float, ...] = (50.0,)
    max_bytes: int = DEFAULT_INSPECT_BYTES
    time_budget_ms: float = DEFAULT_TIME_BUDGET_MS
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS

    def __post_init__(self) -> None:
        if not self.run_id or not self.run_id.strip():
            raise ContractError("run_id 不能为空")
        if "/" in self.run_id or "\\" in self.run_id or ".." in self.run_id:
            raise ContractError(f"run_id 不合法: {self.run_id!r}")
        if bool(self.region_ref) == bool(self.object_ref):
            raise ContractError(
                "region_ref（Region×Image 统计）与 object_ref（对象检查）必须二选一"
            )
        if self.object_type is not None and self.object_type not in OBJECT_TYPES:
            raise ContractError(
                f"object_type 必须是 {'/'.join(OBJECT_TYPES)}: {self.object_type!r}"
            )
        if self.region_ref:
            if not self.image_ref:
                raise ContractError(
                    "灰度/颜色统计必须同时提供 image_ref（Region 本身不含像素值）",
                    kind=KIND_IMAGE_REQUIRED,
                )
            if self.domain_policy not in DOMAIN_POLICIES:
                raise ContractError(
                    f"domain_policy 必须是 {'/'.join(DOMAIN_POLICIES)}: {self.domain_policy!r}"
                )
        if self.detail not in DETAILS:
            raise ContractError(f"detail 必须是 {'/'.join(DETAILS)}: {self.detail!r}")
        if not 1 <= self.limit <= MAX_INSPECT_LIMIT:
            raise ContractError(f"limit 必须在 1..{MAX_INSPECT_LIMIT}")
        if self.offset < 0:
            raise ContractError("offset 必须 >= 0")
        if self.point_offset < 0:
            raise ContractError("point_offset 必须 >= 0")
        if not MIN_INSPECT_BYTES <= self.max_bytes <= MAX_INSPECT_BYTES:
            raise ContractError(
                f"max_bytes 必须在 {MIN_INSPECT_BYTES}..{MAX_INSPECT_BYTES}；"
                f"低于 {MIN_INSPECT_BYTES} 时连最小的合法响应 "
                f'({{"ok": ...}} = {MIN_INSPECT_BYTES} B) 都装不下，'
                "无法保证「输出不超预算」的硬约束",
                kind=KIND_INVALID_REQUEST,
            )
        if not 0 < self.time_budget_ms <= MAX_TIME_BUDGET_MS:
            raise ContractError(f"time_budget_ms 必须在 0..{MAX_TIME_BUDGET_MS}")
        _check_timeout(self.timeout_seconds)
        if self.channel is not None and self.channel != CHANNEL_ALL:
            value = self.channel
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ContractError("channel 必须是 >=1 的整数或 'all'")
        for index in self.object_indices or ():
            if isinstance(index, bool) or not isinstance(index, int) or index < 1:
                raise ContractError("object_indices 必须是 >=1 的整数（HALCON 对象索引从 1 起）")
        for row, column in self.pixels:
            if isinstance(row, bool) or isinstance(column, bool):
                raise ContractError("pixels 必须是 [row, column] 整数坐标")
            if not isinstance(row, int) or not isinstance(column, int):
                raise ContractError("pixels 必须是 [row, column] 整数坐标")
            if row < 0 or column < 0:
                raise ContractError("pixels 的 row/column 必须 >= 0")
        for percent in self.percentiles:
            if not 0 <= float(percent) <= 100:
                raise ContractError("percentiles 取值必须在 0..100")

    @property
    def is_region_stats(self) -> bool:
        return bool(self.region_ref)

    def as_job(self, *, object_name: str, image_name: str | None) -> dict[str, Any]:
        """转成 Worker 作业字段（controller 负责补 job_id/kind）。"""
        return {
            "run_id": self.run_id,
            "object_name": object_name,
            "image_name": image_name,
            "object_type": self.object_type,
            "metrics": list(self.metrics),
            "channel": self.channel,
            "object_indices": list(self.object_indices) if self.object_indices else [],
            "domain_policy": self.domain_policy,
            "detail": self.detail,
            "limit": self.limit,
            "offset": self.offset,
            "point_offset": self.point_offset,
            "pixels": [list(pair) for pair in self.pixels],
            "percentiles": list(self.percentiles),
            "max_bytes": self.max_bytes,
            "time_budget_ms": self.time_budget_ms,
        }


def dumps(payload: Mapping[str, Any]) -> str:
    """统一 JSON 序列化：UTF-8 中文不转义，NaN/Inf 已在 encode_scalar 处理。"""
    return json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False)


def payload_bytes(payload: Mapping[str, Any]) -> int:
    """结果 JSON 在线上真正占用的字节数（与 ``dumps_tool`` 同一口径）。

    MCP 工具返回给 Agent 的是 ``dumps`` 生成的文本（``ensure_ascii=False`` +
    ``indent=2``），因此预算必须按**这段文本的 UTF-8 字节数**判定：
    只数字符会把中文说明与缩进都算少，裁剪后仍可能超出 ``max_bytes``。
    """
    return len(dumps(payload).encode("utf-8"))


# 分页容器：``items``（Tuple/统计）与 ``objects`` 是顶层 list，
# ``pixels`` / ``points`` / ``contours`` 是带自己分页元数据的嵌套 dict。
_BUDGET_PAGE_KEYS = (METRIC_ITEMS, "objects", METRIC_PIXELS, METRIC_CONTOURS, METRIC_POINTS)

# 点集类容器（``points`` / ``contours``）：它们的点偏移与「对象分页 offset」
# 是两个不同的量。M10 r3 起点集有独立的续页参数：
#   - 按对象分页的请求（未显式给 ``object_indices``）用 ``point_offset``；
#   - 显式 ``object_indices`` 的请求继续沿用 ``offset``（向后兼容，语义本来就是点偏移）。
# 无论哪种模式，容器里的 ``offset`` 都只记录点偏移，``next_offset`` 因此可达。
_POINT_SET_KEYS = (METRIC_POINTS, METRIC_CONTOURS)

# 容器内 ``resume`` 字段：告诉调用方「下次该把 next_offset 传给哪个参数」。
RESUME_POINT_OFFSET = "point_offset"
RESUME_OFFSET = "offset"
RESUME_UNSUPPORTED = "unsupported"
POINT_SET_RESUME_NOTE = (
    "点集的 offset 是点偏移，顶层的 offset 是对象分页偏移，两者不可混用："
    "续页时请把本容器的 next_offset 传给 {param}（并保持 offset/object_indices 不变）。"
)
POINT_SET_TRUNCATED_NOTE = (
    "本页连一个点都放不进 max_bytes：没有可续页的位置，请提高 max_bytes 后重试。"
)


_BUDGET_STRING_PREVIEW = 160


def _int_or(value: Any, default: int | None) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return default
    return int(value)


def _page_items(value: Any) -> list[Any] | None:
    """取出分页容器里的数据列表：顶层 list 或嵌套 ``{items: [...]}``。"""
    if isinstance(value, list):
        return value
    if isinstance(value, Mapping):
        items = value.get("items")
        if isinstance(items, list):
            return items
    return None


def _page_total(container: Mapping[str, Any], key: str) -> int | None:
    """分页容器的总项数；点集（points/contours）没有总数时返回 None。"""
    if key == "objects":
        return _int_or(container.get("count"), None)
    if key == METRIC_PIXELS:
        return _int_or(container.get("requested"), None)
    if key == METRIC_ITEMS:
        for name in ("region_count", "objects_total", "length"):
            total = _int_or(container.get(name), None)
            if total is not None:
                return total
        return None
    return _int_or(container.get("length"), None)


def _rewrite_nested_page(
    data: Mapping[str, Any], container: dict[str, Any], key: str, kept: int
) -> None:
    """回写嵌套分页容器（tuple.items / image.pixels / points / contours）的元数据。

    M10 r3 起 ``points`` / ``contours`` 的 ``offset`` **始终是点偏移**：按对象分页
    的请求用独立参数 ``point_offset``，显式 ``object_indices`` 的请求沿用 ``offset``
    （语义本来就是点偏移）。因此 ``next_offset = offset + kept`` 对两者都可达；
    ``resume`` 字段只负责说明「下次把它传给哪个参数」。
    """
    offset = _int_or(container.get("offset"), 0) or 0
    total = _page_total(container, key)
    container["returned"] = kept
    if container.get("mode") == MODE_SUMMARY:
        # summary 模式本来就只给首段采样、不按 offset 翻页（见 summarize_values），
        # 不要把它原有的 next_offset 提示改成不存在的续页位置。
        container["truncated"] = True
        return
    truncated = True if total is None else (offset + kept) < total
    container["truncated"] = truncated
    container["next_offset"] = offset + kept if truncated and kept else None
    if key in _POINT_SET_KEYS:
        if not kept:
            # 一个点都没留住：next_offset 无处可指（指回 offset 会让调用方原地打转）。
            container["resume"] = RESUME_UNSUPPORTED
            container["resume_note"] = POINT_SET_TRUNCATED_NOTE
            return
        param = RESUME_OFFSET if _explicit_indices(data) is not None else RESUME_POINT_OFFSET
        container["resume"] = param
        container["resume_note"] = POINT_SET_RESUME_NOTE.format(param=param)


def _explicit_indices(data: Mapping[str, Any]) -> list[Any] | None:
    """请求里显式给出的 ``object_indices``（存在即不是按 offset 翻页）。"""
    request = data.get("request")
    if isinstance(request, Mapping):
        explicit = request.get("object_indices")
        if isinstance(explicit, list) and explicit:
            return explicit
    return None


def _rewrite_top_level_page(data: dict[str, Any], key: str, kept: int) -> None:
    """回写顶层分页元数据（objects / Region×Image 统计的 items）。"""
    offset = _int_or(data.get("offset"), 0) or 0
    data["returned"] = kept
    if key == METRIC_ITEMS and data.get("mode") == "region_stats":
        # 统计模式按对象分页，每个对象返回 len(channels) 条；裁剪粒度是整组，
        # 所以「覆盖到的对象数」= kept // group，next_offset 也按对象计。
        channels = data.get("channels")
        group = len(channels) if isinstance(channels, list) and channels else 1
        covered = kept // max(1, group)
        indices = data.get("object_indices")
        if isinstance(indices, list):
            data["object_indices"] = indices[:covered]
        if _explicit_indices(data) is not None:
            # 显式 object_indices 不是按 offset 翻页：被裁剪时只能显式标记不完整，
            # 由 budget.trimmed_pages 说明原因，不能让 next_offset 指到错误位置。
            data["truncated"] = True
            data["next_offset"] = None
            return
        total = _page_total(data, key)
        data["truncated"] = total is None or (offset + covered) < total
        data["next_offset"] = offset + covered if data["truncated"] and covered else None
        return
    if _explicit_indices(data) is not None:
        data["truncated"] = True
        data["next_offset"] = None
        return
    total = _page_total(data, key)
    data["truncated"] = total is None or (offset + kept) < total
    data["next_offset"] = offset + kept if data["truncated"] and kept else None


def _apply_page_trim(
    data: dict[str, Any],
    key: str,
    items: Sequence[Any],
    indices: list[int] | None,
    group: int = 1,
) -> None:
    value = data.get(key)
    if isinstance(value, list):
        data[key] = list(items)
        if indices is not None:
            # 统计模式一个对象对应 group 条记录，索引按对象数截断。
            data["object_indices"] = list(indices[: len(items) // group])
        _rewrite_top_level_page(data, key, len(items))
        return
    if isinstance(value, Mapping):
        container = dict(value)
        container["items"] = list(items)
        _rewrite_nested_page(data, container, key, len(items))
        data[key] = container


def _trim_page_to_fit(
    data: dict[str, Any], key: str, max_bytes: int, budget: dict[str, Any]
) -> tuple[int, int]:
    """二分裁剪 ``data[key]`` 的分页项，返回 ``(kept, 原始项数)``。

    裁剪粒度：Region×Image 统计按**完整对象组**（该对象的所有通道）裁剪，
    保证 ``next_offset`` 续页覆盖全部对象；其余容器按单项裁剪。

    每次测量前先把本次裁剪的事实写进 ``budget.trimmed_pages``，所以判定用的
    字节数**包含裁剪说明本身**，不会出现「裁到刚好、加完说明又超预算」。
    """
    items = _page_items(data.get(key))
    if items is None or not items:
        return 0, 0
    original = list(items)
    total = len(original)
    raw_indices = data.get("object_indices")
    original_indices = list(raw_indices) if isinstance(raw_indices, list) else None
    group = 1
    if key == METRIC_ITEMS and data.get("mode") == "region_stats":
        channels = data.get("channels")
        group = len(channels) if isinstance(channels, list) and channels else 1
    group = max(1, min(group, total))
    notes = budget.get("trimmed_pages")

    def apply(kept: int) -> None:
        pages = dict(notes) if isinstance(notes, Mapping) else {}
        pages[key] = {"returned": kept, "available_in_page": total}
        budget["trimmed_pages"] = pages
        _apply_page_trim(data, key, original[:kept], original_indices, group)

    low, high = 0, total // group
    best = 0
    while low < high:
        middle = (low + high + 1) // 2
        apply(middle * group)
        if payload_bytes(data) <= max_bytes:
            best = middle
            low = middle
        else:
            high = middle - 1
    kept = best * group
    apply(kept)
    return kept, total


def fit_budget(payload: Mapping[str, Any], max_bytes: int) -> dict[str, Any]:
    """按 JSON 字节上限裁剪分页结果，并**显式**标注裁掉了什么。

    按「代价从小到大」逐级降级，每一步都写进 ``budget``：

    1. 裁分页容器尾部（顶层 ``items`` / ``objects``，嵌套 ``pixels`` /
       ``points`` / ``contours``），并**回写** ``returned`` / ``truncated`` /
       ``next_offset`` / ``object_indices``，保证按 ``next_offset`` 续页可达全部数据；
    2. 长字符串截成预览（``note`` 之类的说明可以短，不能把结果挤爆）；
    3. 仍超限则只保留标量骨架，并列出 ``dropped_for_budget``。

    每一级都用与线上工具输出**完全一致**的序列化（``dumps``：``ensure_ascii=False``
    + ``indent=2``）的 UTF-8 字节数判定（二分查找最大可行前缀），所以预算说明
    本身占的字节、中文多字节与缩进都被算进去，不会出现「裁完仍超预算」。
    绝不静默截断：任何一步生效都会在 ``budget.trimmed`` / ``trimmed_pages`` /
    ``dropped_for_budget`` 里留痕。
    """
    if max_bytes < MIN_INSPECT_BYTES:
        # 前置条件：低于该值连 ``{"ok": false}``（17 B）都放不下，
        # 「输出不超预算」无解。调用方（``InspectRequest``）已在请求校验阶段拒绝，
        # 这里再守一道，避免内部调用绕过校验后发出越界响应。
        raise ContractError(
            f"max_bytes 必须 >= {MIN_INSPECT_BYTES}（当前 {max_bytes}）："
            "更小的预算连最小的合法响应都放不下",
            kind=KIND_INVALID_REQUEST,
        )
    data = dict(payload)
    # 与 Inspector 自己的时间预算合并：同一个 budget 字段同时说明字节与耗时约束。
    existing = data.get("budget")
    budget: dict[str, Any] = dict(existing) if isinstance(existing, Mapping) else {}
    budget.update({"max_bytes": max_bytes, "bytes_truncated": False, "trimmed": []})
    data["budget"] = budget
    if payload_bytes(data) <= max_bytes:
        return data

    budget["bytes_truncated"] = True
    # 说明性长字符串先缩短：它们信息密度最低，先砍它们才不会误伤真实数据。
    shortened: list[str] = []
    for key, value in list(data.items()):
        if payload_bytes(data) <= max_bytes:
            break
        if not isinstance(value, str) or len(value) <= _BUDGET_STRING_PREVIEW:
            continue
        data[key] = value[:_BUDGET_STRING_PREVIEW] + "…（因字节预算被截断）"
        shortened.append(key)
    if shortened:
        budget["shortened_strings"] = shortened

    # 先裁**最大**的分页容器：它占字节最多，保留小容器（例如用户明确要的点集）更有价值。
    present = [key for key in _BUDGET_PAGE_KEYS if _page_items(data.get(key))]
    present.sort(key=lambda key: -payload_bytes({key: data[key]}))
    for key in present:
        if payload_bytes(data) <= max_bytes:
            break
        # 先占位，保证裁剪判定时预算说明本身的字节已经计入。
        if key not in budget["trimmed"]:
            budget["trimmed"].append(key)
        kept, total = _trim_page_to_fit(data, key, max_bytes, budget)
        if kept >= total:
            budget["trimmed"].remove(key)
            pages = budget.get("trimmed_pages")
            if isinstance(pages, Mapping):
                pages = {name: note for name, note in pages.items() if name != key}
                if pages:
                    budget["trimmed_pages"] = pages
                else:
                    budget.pop("trimmed_pages", None)
        elif kept == 0:
            # 单条都塞不进预算：翻页无从续起，必须直接告诉调用方提高 max_bytes。
            budget.setdefault("cannot_fit_single_item", []).append(key)

    if payload_bytes(data) > max_bytes:
        # 连一条记录都放不下（通常是 max_bytes 小于「固定协议外壳」本身）。
        # 逐级退化成更小的骨架，保证输出**始终**不超预算，并让调用方看得出
        # 「还有多少没发」以及该把 max_bytes 提到多少。
        budget["oversized"] = True
        skeleton_keys = (
            "ok",
            "mode",
            "object_type",
            "object_name",
            "run_id",
            "offset",
            "limit",
            "returned",
            "truncated",
            "next_offset",
            "count",
            "region_count",
            "objects_total",
            "channels",
        )
        skeleton = {key: data[key] for key in skeleton_keys if key in data}
        dropped = sorted(key for key in data if key not in skeleton and key != "budget")
        full_budget = dict(budget)
        candidates: list[dict[str, Any]] = []
        for budget_view in (
            full_budget,
            {
                key: full_budget[key]
                for key in ("max_bytes", "bytes_truncated", "oversized", "trimmed")
                if key in full_budget
            },
        ):
            for note, extra in (
                (
                    f"max_bytes 小于固定协议外壳，已退化为分页骨架；请提高 max_bytes"
                    f"（当前 {max_bytes}，建议 >= 8192）",
                    {"dropped_for_budget": dropped},
                ),
                ("max_bytes 过小，已退化为分页骨架；请提高 max_bytes", {}),
                (None, {}),
            ):
                candidate = dict(skeleton)
                candidate.update(extra)
                candidate["budget"] = budget_view
                if note is not None:
                    candidate["note"] = note
                candidates.append(candidate)
        # 更小的兜底档：优先保住「本页没有任何数据」这个语义（truncated=true 且
        # next_offset=null），再退到只留结论。裸 ``{"ok": ...}`` 会让人把「什么都
        # 没返回」读成「成功且没有数据」，所以不再提供这一档。
        verdict = bool(data.get("ok", True))
        for minimal in (
            {"truncated": True, "returned": 0, "next_offset": None},
            {"truncated": True, "returned": 0},
        ):
            candidates.append({"ok": verdict, **minimal, "budget": {"oversized": True}})
        candidates.append({"ok": verdict, "budget": {"oversized": True}})
        for candidate in candidates:
            if payload_bytes(candidate) <= max_bytes:
                data = candidate
                break
        else:
            # 只有在 max_bytes < MIN_INSPECT_BYTES 时才会走到这里，而该区间已在
            # 函数入口被拒绝。真到了这一步说明下界被绕过——宁可报错也不发越界响应。
            raise ContractError(
                f"max_bytes={max_bytes} 连最小骨架都放不下（需要 >= "
                f"{payload_bytes({'ok': False, 'budget': {'oversized': True}})} B）",
                kind=KIND_INVALID_REQUEST,
            )
    return data


def stat_metric_sources(metrics: Iterable[str]) -> dict[str, str]:
    """每个指标的计算来源，便于验收逐项追溯（不猜测、不合并）。"""
    sources: dict[str, str] = {}
    for metric in metrics:
        if metric in (STAT_MEAN, STAT_STDDEV):
            sources[metric] = "halcon:intensity"
        elif metric == STAT_VARIANCE:
            sources[metric] = "halcon:intensity.deviation**2"
        elif metric in (STAT_MIN, STAT_MAX, STAT_RANGE):
            sources[metric] = "halcon:min_max_gray(percent=0)"
        elif metric == STAT_VALID_PIXEL_COUNT:
            sources[metric] = "halcon:area_center(effective_region)"
        elif metric == STAT_PERCENTILES:
            sources[metric] = "python:nearest_rank(raw_pixels)"
        elif metric == STAT_HISTOGRAM:
            sources[metric] = "halcon:gray_histo(256_bins)"
        elif metric == STAT_ENTROPY:
            sources[metric] = "halcon:entropy_gray"
    return sources


__all__ = [
    "ALLOWED_METRICS",
    "CAPTURE_POLICIES",
    "CAPTURE_POLICY_LIGHTWEIGHT",
    "CAPTURE_POLICY_NONE",
    "DEFAULT_CAPTURE_POLICY",
    "LIGHTWEIGHT_MAX_STRING_BYTES",
    "LIGHTWEIGHT_MAX_TOTAL_BYTES",
    "LIGHTWEIGHT_MAX_TOTAL_ITEMS",
    "LIGHTWEIGHT_MAX_TUPLE_ITEMS",
    "LIGHTWEIGHT_MAX_VARIABLE_BYTES",
    "LIGHTWEIGHT_MAX_VARIABLES",
    "CHANNEL_ALL",
    "COORDINATE_NOTE",
    "DEFAULT_INSPECT_BYTES",
    "DEFAULT_INSPECT_LIMIT",
    "DEFAULT_METRICS",
    "DEFAULT_SAMPLE_LIMIT",
    "DEFAULT_STAT_METRICS",
    "DEFAULT_TIME_BUDGET_MS",
    "DEFAULT_TIMEOUT_SECONDS",
    "DETAILS",
    "DEFAULT_RESPONSE_DETAIL",
    "DETAIL_ITEMS",
    "DETAIL_SUMMARY",
    "DOMAIN_INTERSECTION",
    "DOMAIN_POLICIES",
    "DOMAIN_REGION_ONLY",
    "EXPENSIVE_STAT_METRICS",
    "EXIT_CANCELLED",
    "EXIT_FAILED",
    "EXIT_OK",
    "EXIT_TIMEOUT",
    "EXIT_WORKER_CRASHED",
    "IMAGE_METRICS",
    "InspectRequest",
    "KIND_CANCELLED",
    "KIND_CHANNEL_REQUIRED",
    "KIND_CROSS_RUN_REFERENCE",
    "KIND_CWD_DEPENDENT_PATH",
    "KIND_IMAGE_REQUIRED",
    "KIND_INPUT_MISSING",
    "KIND_INPUT_NOT_INITIALIZED",
    "KIND_INVALID_CHANNEL",
    "KIND_INVALID_REQUEST",
    "KIND_LICENSE",
    "KIND_NATIVE_CRASH",
    "KIND_OBJECT_EXPIRED",
    "KIND_OBJECT_INDEX_OUT_OF_RANGE",
    "KIND_OBJECT_NOT_FOUND",
    "KIND_OPERATOR_PARAM",
    "KIND_OUTPUT_LIMIT",
    "KIND_PARAM_NOT_FOUND",
    "KIND_PIXEL_OUT_OF_RANGE",
    "KIND_PROGRAM_FORMAT",
    "KIND_PROGRAM_MISSING",
    "KIND_PROGRAM_SYNTAX",
    "KIND_TIMEOUT",
    "KIND_TYPE_MISMATCH",
    "KIND_UNKNOWN",
    "KIND_UNSUPPORTED_METRIC",
    "KIND_VARIABLE_NOT_FOUND",
    "MAX_CAPTURE_NAMES",
    "MAX_INSPECT_BYTES",
    "MAX_INSPECT_LIMIT",
    "MIN_INSPECT_BYTES",
    "INPUT_SOURCE_DECLARED",
    "INPUT_SOURCE_ICONIC",
    "INPUT_SOURCE_STATIC",
    "MAX_SAMPLE_LIMIT",
    "MAX_TIMEOUT_SECONDS",
    "MODES",
    "MODE_ITEMS",
    "MODE_SUMMARY",
    "OBJECT_TYPES",
    "POINT_SET_RESUME_NOTE",
    "POINT_SET_TRUNCATED_NOTE",
    "RESUME_OFFSET",
    "RESUME_POINT_OFFSET",
    "RESUME_UNSUPPORTED",
    "OBJECT_TYPE_IMAGE",
    "OBJECT_TYPE_OTHER",
    "OBJECT_TYPE_REGION",
    "OBJECT_TYPE_TUPLE",
    "OBJECT_TYPE_XLD",
    "REGION_METRICS",
    "REGION_STAT_METRICS",
    "RESPONSE_DETAILS",
    "RESPONSE_DETAIL_COMPACT",
    "RESPONSE_DETAIL_FULL",
    "STATUSES",
    "STATUS_EXIT_CODES",
    "STATUS_CANCELLED",
    "STATUS_FAILED",
    "STATUS_OK",
    "STATUS_REJECTED",
    "STATUS_TIMEOUT",
    "STATUS_WORKER_CRASHED",
    "STAT_ENTROPY",
    "STAT_HISTOGRAM",
    "STAT_MAX",
    "STAT_MEAN",
    "STAT_MIN",
    "STAT_PERCENTILES",
    "STAT_RANGE",
    "STAT_STDDEV",
    "STAT_VALID_PIXEL_COUNT",
    "STAT_VARIANCE",
    "TUPLE_METRICS",
    "ValidateRequest",
    "VARIANCE_NOTE",
    "XLD_METRICS",
    "BodyNode",
    "ConstantRewrite",
    "ContractError",
    "RunRecord",
    "RunRequest",
    "RuntimeFailure",
    "SampleSpec",
    "aggregate_dev_calls",
    "body_nodes",
    "classify_runtime_error",
    "compact_capture_result",
    "compact_edit_result",
    "compact_run_result",
    "compact_validate_result",
    "describe_value",
    "discover_input_paths",
    "dumps",
    "encode_scalar",
    "file_sha256",
    "fit_budget",
    "hash_inputs",
    "map_error_location",
    "new_run_id",
    "normalize_metrics",
    "parse_error_location",
    "parse_operator_name",
    "payload_bytes",
    "resolve_object_ref",
    "rewrite_constants",
    "snapshot_hashes",
    "split_object_ref",
    "stat_metric_sources",
    "summarize_values",
    "validate_response_detail",
]
